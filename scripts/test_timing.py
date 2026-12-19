"""Run the unit tests and fail when one test module takes longer than a time limit.

Same tests as `python -m unittest discover -s tests -t . -q`, run in this process one module
at a time, so a module that grows slow (for example a full `--suite all` benchmark run sneaking
back into tests/test_benchmark.py) fails CI with its name and seconds instead of passing quietly.

Two limits apply to each module:
  * --limit, wall-clock seconds, the same for every module (CI: 30 s);
  * its own budget in tests/time_budgets.json, CPU seconds of this process and its children.
    CPU time barely moves with the load of the rest of the machine, so a budget can sit close to
    what the module really costs and still hold on a busy Mac. A module with no budget fails before any test runs;
    --record-budgets writes the table again from this run (CPU x 2 + 1 s, rounded up).

    python scripts/test_timing.py                 # limit 30 s per module, plus the budgets
    python scripts/test_timing.py --limit 5 --top 10
    python scripts/test_timing.py --module tests.test_benchmark
    python scripts/test_timing.py --limit 1000 --record-budgets

Exit status: 0 when every test passes and every module is under both limits, 1 otherwise.
"""
import argparse
import json
import math
import os
import sys
import time
import unittest
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Seconds per module. CI's whole unit test step takes about 2 minutes, its heaviest modules about 10 s;
# the full benchmark measurement GOA-35 removed from tests/test_benchmark.py took 80 s there.
# A Mac runs these git-heavy tests about 5x slower than CI, so pass a larger --limit locally.
DEFAULT_LIMIT = 30.0
BUDGETS = "tests/time_budgets.json"  # relative to --top; no file there means no budgets
BUDGET_HEADROOM, BUDGET_FLOOR_S = 2.0, 1.0


def read_budgets(text):
    """Module -> CPU seconds from the budget table's JSON: every key but "note" names a module. Tables written
    before PRE-2966 kept them under "modules"; both read the same."""
    data = json.loads(text)
    mods = data.get("modules") if isinstance(data.get("modules"), dict) else data
    return {k: v for k, v in mods.items() if k != "note"}


def budget_for(cpu):
    """The CPU budget recorded for a module that took `cpu` seconds."""
    return float(math.ceil(cpu * BUDGET_HEADROOM + BUDGET_FLOOR_S))


def _flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _flatten(item)
        else:
            yield item


def _module_of(test):
    mod = type(test).__module__
    if mod == "unittest.loader":  # import error placeholder (_FailedTest): its id names the module
        return test.id().rsplit(".", 1)[-1] if "." in test.id() else test.id()
    return mod


def _cpu():
    """CPU seconds of this process and its finished children (git, the benchmark CLI)."""
    t = os.times()
    return t.user + t.system + t.children_user + t.children_system


def group_by_module(suite):
    groups = OrderedDict()
    for test in _flatten(suite):
        groups.setdefault(_module_of(test), []).append(test)
    return groups


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--limit", type=float, default=DEFAULT_LIMIT, help="seconds allowed per test module (default: %(default)s)")
    p.add_argument("--start", default="tests", help="discovery start directory (default: tests)")
    p.add_argument("--top", default=str(ROOT), help="top-level directory (default: repository root)")
    p.add_argument("--module", action="append", default=[], help="time only this module (repeatable)")
    p.add_argument("--budgets", default=None, help="per-module CPU budget table (default: <top>/%s)" % BUDGETS)
    p.add_argument("--record-budgets", action="store_true", help="write the budget table from this run's CPU times")
    p.add_argument("--show", type=int, default=5, help="how many of the slowest modules to list (default: 5)")
    args = p.parse_args(argv)

    top = str(Path(args.top).resolve())
    if top not in sys.path:
        sys.path.insert(0, top)
    start = Path(args.start)
    if not start.is_absolute():
        start = Path(top) / start
    budgets_path = Path(args.budgets) if args.budgets else Path(top) / BUDGETS
    budgets = None
    if budgets_path.is_file() and not args.record_budgets:
        budgets = read_budgets(budgets_path.read_text(encoding="utf-8"))
    suite = unittest.defaultTestLoader.discover(str(start), top_level_dir=top)
    groups = group_by_module(suite)
    if args.module:
        groups = OrderedDict((m, t) for m, t in groups.items() if m in args.module)
        missing = [m for m in args.module if m not in groups]
        if missing:
            print("test_timing: no tests found in %s" % ", ".join(missing), file=sys.stderr)
            return 1
    if budgets is not None:
        # Checked before any test runs: a new module with no budget fails in a second, not after a minute of tests.
        unbudgeted = [m for m in groups if m not in budgets]
        if unbudgeted:
            print("test_timing: FAILED before running, no cpu budget in %s for: %s (add one, or record it with "
                  "python scripts/test_timing.py --record-budgets --module <module>)" % (budgets_path.name, ", ".join(unbudgeted)),
                  file=sys.stderr)
            return 1

    result = unittest.TextTestResult(unittest.runner._WritelnDecorator(sys.stderr), True, 0)
    timings = []
    t_all = time.perf_counter()
    result.startTestRun()
    for mod, tests in groups.items():
        t0, c0 = time.perf_counter(), _cpu()
        unittest.TestSuite(tests).run(result)  # a top-level run: tears down this module's fixtures itself
        result._previousTestClass = None  # so the next module does not tear them down a second time
        result._moduleSetUpFailed = False
        timings.append((time.perf_counter() - t0, mod, len(tests), _cpu() - c0))
    result.stopTestRun()
    total = time.perf_counter() - t_all

    result.printErrors()
    timings.sort(reverse=True)
    slow = [t for t in timings if t[0] > args.limit]
    over_budget = [t for t in timings if budgets is not None and t[1] in budgets and t[3] > budgets[t[1]]]
    print("test_timing: %d tests in %d modules, %.1fs total, limit %.1fs per module (wall clock; cpu includes child processes)%s"
          % (result.testsRun, len(timings), total, args.limit,
             "; cpu budgets from %s" % budgets_path.name if budgets is not None else ""), file=sys.stderr)
    flagged = {t[1] for t in slow + over_budget}
    for secs, mod, n, cpu in [t for i, t in enumerate(timings) if i < args.show or t[1] in flagged]:
        mark = "  OVER LIMIT" if secs > args.limit else ""
        if budgets is not None and mod in budgets:
            mark += "  (budget cpu %.0fs%s)" % (budgets[mod], ", OVER BUDGET" if cpu > budgets[mod] else "")
        print("  %6.2fs  %s (%d tests, cpu %.2fs)%s" % (secs, mod, n, cpu, mark), file=sys.stderr)

    ok = True
    if not result.wasSuccessful():
        failed = ", ".join(test.id() for test, _ in result.failures + result.errors)
        print("test_timing: FAILED (failures=%d, errors=%d): %s" % (len(result.failures), len(result.errors), failed),
              file=sys.stderr)
        ok = False
    if slow:
        print("test_timing: FAILED, %d module(s) over %.1fs: %s" % (
            len(slow), args.limit, ", ".join("%s %.2fs" % (t[1], t[0]) for t in slow)), file=sys.stderr)
        ok = False
    if over_budget:
        print("test_timing: FAILED, %d module(s) over their cpu budget: %s" % (
            len(over_budget), ", ".join("%s cpu %.2fs > %.0fs" % (t[1], t[3], budgets[t[1]]) for t in over_budget)), file=sys.stderr)
        ok = False
    if args.record_budgets:
        old = {}
        if budgets_path.is_file():
            old = read_budgets(budgets_path.read_text(encoding="utf-8"))
        mods = dict(old)
        mods.update({mod: budget_for(cpu) for _, mod, _, cpu in timings})
        # Flat: a module's budget is a top-level key, so a one-line check can read it as b["tests.test_x"].
        budgets_path.write_text(json.dumps(dict({
            "note": "CPU seconds (this process and its children) each test module may take, one key per module; "
                    "written by scripts/test_timing.py --record-budgets as measured CPU x %.1f + %.0f s, rounded up"
                    % (BUDGET_HEADROOM, BUDGET_FLOOR_S)}, **dict(sorted(mods.items()))), indent=2) + "\n", encoding="utf-8")
        print("test_timing: wrote %d budgets to %s" % (len(mods), budgets_path), file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
