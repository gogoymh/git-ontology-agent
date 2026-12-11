"""GOA-86 check: tests/time_budgets.json was recorded again after reopening an agent stopped starting git for
refs, history and states. Over the modules GOA-85 budgeted, the CPU budgets must add up to less than they did at
the GOA-85 merge, and every test module must have a budget. Exit 0 when that holds."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOA85 = "5fb6c04"  # the GOA-85 merge, whose budgets were recorded before these reads moved to Python


def main():
    old = json.loads(subprocess.run(["git", "-C", str(ROOT), "show", f"{GOA85}:tests/time_budgets.json"],
                                    capture_output=True, text=True, check=True).stdout)["modules"]
    new = json.loads((ROOT / "tests" / "time_budgets.json").read_text(encoding="utf-8"))
    new = new.get("modules", new)  # flat since PRE-2966: one top-level key per module
    before = sum(old.values())
    after = sum(new.get(m, float("inf")) for m in old)
    ok = after < before
    print("%s budgets of the %d GOA-85 modules: %s s (GOA-85 %s s)" % ("ok" if ok else "FAIL", len(old), after, before))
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
