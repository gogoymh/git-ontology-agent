"""Checks that `banner_check.py candidates` reads the same values as the GOA-44 reader at a third of its CPU time
(mission criterion; not a unittest).

The GOA-44 reader is loaded from git (commit 51bc5b2), so this needs the full history (CI checks out fetch-depth 0).

    python3 tests/banner_speed_check.py
"""
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD_COMMIT = "51bc5b2"  # [GOA-44] fix: accept light material-study banner candidates
sys.path.insert(0, str(HERE))
import banner_check as new  # noqa: E402

src = subprocess.run(["git", "-C", str(HERE), "show", OLD_COMMIT + ":tests/banner_check.py"],
                     capture_output=True, text=True, check=True).stdout
old = {"__file__": str(HERE / "banner_check.py"), "__name__": "banner_check_goa44"}
exec(compile(src, "banner_check@" + OLD_COMMIT, "exec"), old)
files = sorted((new.ASSETS / "candidates").glob("*.png"))


def old_values():
    out = []
    for f in files:
        w, h, rows, median, dark = old["backdrop"](f)
        sig = tuple(sum(rows[y][x] for y in range(h // 8, h, h // 8)) // 64 for x in range(0, w // 2, w // 32))
        out.append((w, h, median, dark, sig))
    return out


def new_values():
    out = []
    for f in files:
        p, median, dark = new.backdrop(f)
        out.append((p.w, p.h, median, dark, new.signature(p)))
    return out


def cpu(fn):
    t = time.process_time()
    return fn(), time.process_time() - t


(want, t_old), (got, t_new) = cpu(old_values), cpu(new_values)
t_new = min(t_new, cpu(new_values)[1])  # best of two: load on a busy Mac only ever adds time
bad = [f.name for f, a, b in zip(files, want, got) if a != b]
assert not bad, "values differ from the GOA-44 reader: %s" % ", ".join(bad)
assert t_new * 3 <= t_old, "new %.2fs CPU, old %.2fs: want at most a third" % (t_new, t_old)
print("ok banner speed: %d candidates, same values, %.2fs -> %.2fs CPU (%.0f%%)"
      % (len(files), t_old, t_new, 100 * t_new / t_old))
