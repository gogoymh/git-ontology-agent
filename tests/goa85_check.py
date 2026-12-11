"""GOA-85 check: tests/time_budgets.json was recorded again after the scenario tests started copying a template
repository. The five slowest scenario modules of GOA-84 must now be budgeted at half their GOA-84 CPU budget or
less, and every test module must have a budget. Exit 0 when that holds."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOA84 = "718beb4"  # the GOA-84 merge, whose budgets were recorded before the templates
SLOWEST = ("tests.test_tell_request", "tests.test_city_question", "tests.test_open_question",
           "tests.test_budget_from", "tests.test_city_dropped")


def main():
    old = json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{GOA84}:tests/time_budgets.json"],
                                    capture_output=True, text=True, check=True).stdout)["modules"]
    new = json.loads((ROOT / "tests" / "time_budgets.json").read_text(encoding="utf-8"))
    new = new.get("modules", new)  # flat since PRE-2966: one top-level key per module
    ok = True
    for mod in SLOWEST:
        half = old[mod] / 2
        good = new.get(mod, float("inf")) <= half
        ok &= good
        print("%s %s: budget %s s (GOA-84 %s s, at most %s s)" % ("ok" if good else "FAIL", mod, new.get(mod), old[mod], half))
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    mods = {type(t).__module__ for s in suite for c in s for t in c} - {"unittest.loader"}
    missing = sorted(m for m in mods if m not in new)
    if missing:
        ok = False
        print("FAIL no budget for: " + ", ".join(missing))
    else:
        print("ok every one of %d test modules has a budget" % len(mods))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
