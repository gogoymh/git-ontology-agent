"""GOA-95 check: a long conversation's loose objects are packed by Python when it is opened (no `git gc`).

    python3 tests/goa95_check.py reopen   # packed while opening: no git process, same open requests and history
    python3 tests/goa95_check.py gain     # 60 turns: two object files, under half the disk, a faster reopen

Exit 0 when the check holds."""
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REOPEN = """
import json, sys
from goa.agent import Agent
a = Agent(sys.argv[1], lang="en")
print(json.dumps([[[t.branch, t.requests, t.title] for t in a.open_tasks()], a.n, a.clock, a.history()]))
"""


def reopen():
    from goa import packfile
    from goa.agent import Agent
    from tests.test_pack_write import loose, packs, talk
    tmp = tempfile.mkdtemp(prefix="goa95-reopen-")
    try:
        path = os.path.join(tmp, "conv")
        talk(path, 22, open_one=True)
        with mock.patch.object(packfile, "LOOSE_LIMIT", 0):  # read it once more while every object is loose
            a = Agent(path, lang="en")
            expect = json.loads(json.dumps([[[t.branch, t.requests, t.title] for t in a.open_tasks()], a.n, a.clock,
                                            a.history()]))
        before = len(loose(path))
        calls, shim = os.path.join(tmp, "calls"), os.path.join(tmp, "bin", "git")
        os.makedirs(os.path.dirname(shim))
        with open(shim, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nexec "%s" "$@"\n' % (calls, shutil.which("git")))
        os.chmod(shim, 0o755)
        env = {**os.environ, "PATH": os.path.dirname(shim) + os.pathsep + os.environ.get("PATH", "")}
        ok = before > packfile.LOOSE_LIMIT and len(expect[0]) == 1 and len(expect[3]) > 20
        print("before: %d loose objects, %d open request(s), %d history turns" % (before, len(expect[0]), len(expect[3])))
        for what in ("opened and packed", "opened again"):
            res = subprocess.run([sys.executable, "-c", REOPEN, path], cwd=str(ROOT), env=env,
                                 capture_output=True, text=True)
            started = open(calls, encoding="utf-8").read().splitlines() if os.path.exists(calls) else []
            same = res.returncode == 0 and json.loads(res.stdout) == expect
            print("%s: %d loose objects, packs of %s, same open requests and history: %s, git processes: %d %s"
                  % (what, len(loose(path)), packs(path), same, len(started), started))
            if not same:
                print(res.stderr[-2000:])
            ok = ok and same and not started and not loose(path) and packs(path) == [before]
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def usage(path):
    """(files, bytes the file system holds for them) under the objects folder."""
    files = [os.path.join(root, f) for root, _, names in os.walk(os.path.join(path, ".git", "objects")) for f in names]
    return len(files), sum(os.stat(f).st_blocks * 512 for f in files)


def gain(rounds=15):
    from goa import packfile
    from goa.agent import Agent
    from tests.test_pack_write import talk
    tmp = tempfile.mkdtemp(prefix="goa95-gain-")
    try:
        path, packed = os.path.join(tmp, "loose"), os.path.join(tmp, "packed")
        talk(path, 60)
        shutil.copytree(path, packed)
        Agent(packed, lang="en")  # packs it

        def opened(where, limit):
            with mock.patch.object(packfile, "LOOSE_LIMIT", limit):
                t = time.process_time()  # CPU time: the rest of the machine barely moves it
                Agent(where, lang="en").history()
                return time.process_time() - t

        opened(path, 0), opened(packed, packfile.LOOSE_LIMIT)  # warm the file cache
        a, b = [], []
        for _ in range(rounds):
            a.append(opened(path, 0))  # 0: left loose, as before this change
            b.append(opened(packed, packfile.LOOSE_LIMIT))
        (files_a, bytes_a), (files_b, bytes_b) = usage(path), usage(packed)
        cpu_a, cpu_b = statistics.median(a), statistics.median(b)
        print("60 turns, loose:  %4d object files, %5d KiB on disk, reopen + history %.1f ms CPU"
              % (files_a, bytes_a // 1024, cpu_a * 1000))
        print("60 turns, packed: %4d object files, %5d KiB on disk, reopen + history %.1f ms CPU (%.1fx less disk, %.1fx faster)"
              % (files_b, bytes_b // 1024, cpu_b * 1000, bytes_a / bytes_b, cpu_a / cpu_b))
        return files_b == 2 and bytes_b * 2 < bytes_a and cpu_b < cpu_a
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    checks = {"reopen": reopen, "gain": gain}
    if what not in checks:
        sys.exit("usage: goa95_check.py reopen|gain")
    sys.exit(0 if checks[what]() else 1)
