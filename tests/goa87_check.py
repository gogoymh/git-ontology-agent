"""GOA-87 check: cancelling a request and opening a new conversation stopped starting git, and the CPU budgets
of tests.test_open_cancel and tests.test_idle_cancel were recorded again. Exit 0 when:
  * every test module has a budget, and neither cancel module's budget is above the one at the GOA-86 merge;
  * both modules pass inside their budgets (scripts/test_timing.py);
  * both start fewer git processes than they did at the GOA-86 merge, counted by a `git` first on PATH."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOA86 = "60655e5"  # the GOA-86 merge, before close() and ensure_main() stopped starting git
MODULES = ("tests.test_open_cancel", "tests.test_idle_cancel")
# git processes each module started at the GOA-86 merge (counted the same way): update-ref -d, init, symbolic-ref
# and the tests' own `git log --merges`
BEFORE = {"tests.test_open_cancel": 24, "tests.test_idle_cancel": 23}


def budgets_ok():
    old = json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{GOA86}:tests/time_budgets.json"],
                                    capture_output=True, text=True, check=True).stdout)["modules"]
    new = json.loads((ROOT / "tests" / "time_budgets.json").read_text(encoding="utf-8"))
    new = new.get("modules", new)  # flat since PRE-2966: one top-level key per module
    ok = True
    for m in MODULES:
        good = new.get(m, float("inf")) <= old[m]
        ok &= good
        print("%s %s budget %s s (GOA-86 %s s)" % ("ok" if good else "FAIL", m, new.get(m), old[m]))
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    mods = {type(t).__module__ for s in suite for c in s for t in c} - {"unittest.loader"}
    missing = sorted(m for m in mods if m not in new)
    if missing:
        print("FAIL no budget for: " + ", ".join(missing))
        return False
    print("ok every one of %d test modules has a budget" % len(mods))
    return ok


def timing_ok():
    args = [sys.executable, str(ROOT / "scripts" / "test_timing.py"), "--limit", "1000"]
    for m in MODULES:
        args += ["--module", m]
    res = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True)
    print("\n".join(l for l in res.stderr.splitlines() if "tests." in l or "FAIL" in l))
    return res.returncode == 0


def processes_ok():
    real = shutil.which("git")
    tmp = tempfile.mkdtemp(prefix="goa87-git-")
    try:
        calls = os.path.join(tmp, "calls")
        shim = os.path.join(tmp, "git")
        with open(shim, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nexec "%s" "$@"\n' % (calls, real))
        os.chmod(shim, 0o755)
        env = {**os.environ, "PATH": tmp + os.pathsep + os.environ.get("PATH", "")}
        ok = True
        for m in MODULES:
            open(calls, "w").close()
            res = subprocess.run([sys.executable, "-m", "unittest", m, "-q"], cwd=str(ROOT), env=env,
                                 capture_output=True, text=True)
            with open(calls, encoding="utf-8") as f:
                lines = [l for l in f.read().splitlines() if l]
            kinds = sorted({" ".join(l.split()[2:4] if l.startswith("-C ") else l.split()[:2]) for l in lines})
            good = res.returncode == 0 and len(lines) < BEFORE[m]
            ok &= good
            print("%s %s started %d git processes (GOA-86 %d): %s%s" % (
                "ok" if good else "FAIL", m, len(lines), BEFORE[m], ", ".join(kinds) or "none",
                "" if res.returncode == 0 else "\n" + res.stderr[-2000:]))
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ok = budgets_ok()
    ok = timing_ok() and ok
    ok = processes_ok() and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
