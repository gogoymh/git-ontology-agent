"""GOA-92 check: a conversation git packed (`git gc`) is reopened by reading its .idx/.pack files in Python.

    python3 tests/goa92_check.py processes   # reopening it and reading its history starts no git process
    python3 tests/goa92_check.py speed       # reopening it is faster than through `git cat-file --batch`

Exit 0 when the check holds."""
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
import sys
from goa.agent import Agent
a = Agent(sys.argv[1], lang="en")
tasks = [(t.branch, t.requests) for t in a.open_tasks()]
history = a.history()
assert tasks == [("req/2", ["req.2", "req.3"])], tasks
assert [h["type"] for h in history][:2] == ["user", "answer"], history
print("reopened: %d open task(s), %d history turn(s), request counter %d" % (len(tasks), len(history), a.n))
"""


def packed_conversation(folder):
    from tests.test_git_reads import conversation
    path = os.path.join(folder, "conv")
    conversation(path)
    subprocess.run(["git", "-C", path, "gc", "-q", "--prune=now"], check=True, capture_output=True)
    subprocess.run(["git", "-C", path, "pack-refs", "--all"], check=True, capture_output=True)
    loose = [d for d in os.listdir(os.path.join(path, ".git", "objects")) if len(d) == 2]
    assert not loose, loose
    return path


def processes():
    tmp = tempfile.mkdtemp(prefix="goa92-git-")
    try:
        path = packed_conversation(tmp)
        calls, shim = os.path.join(tmp, "calls"), os.path.join(tmp, "bin", "git")
        os.makedirs(os.path.dirname(shim))
        with open(shim, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nexec "%s" "$@"\n' % (calls, shutil.which("git")))
        os.chmod(shim, 0o755)
        env = {**os.environ, "PATH": os.path.dirname(shim) + os.pathsep + os.environ.get("PATH", "")}
        res = subprocess.run([sys.executable, "-c", REOPEN, path], cwd=str(ROOT), env=env,
                             capture_output=True, text=True)
        started = open(calls, encoding="utf-8").read().splitlines() if os.path.exists(calls) else []
        print(res.stdout.strip() or res.stderr[-2000:])
        print("git processes started while reopening: %d %s" % (len(started), started))
        return res.returncode == 0 and not started
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def speed(rounds=9):
    from goa import packfile
    from goa.agent import Agent
    tmp = tempfile.mkdtemp(prefix="goa92-speed-")
    try:
        path = packed_conversation(tmp)

        def reopen():
            t = time.perf_counter()
            agent = Agent(path, lang="en")
            agent.history()
            return time.perf_counter() - t

        python, git = [], []
        reopen()  # warm the file cache
        for _ in range(rounds):
            python.append(reopen())
            with mock.patch.object(packfile.Packs, "read", return_value=None):  # every packed object from git
                git.append(reopen())
        p, g = statistics.median(python), statistics.median(git)
        print("reopen + history of a packed conversation, median of %d: Python %.1f ms, git cat-file %.1f ms (%.1fx)"
              % (rounds, p * 1000, g * 1000, g / p))
        return p < g
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    checks = {"processes": processes, "speed": speed}
    if what not in checks:
        sys.exit("usage: goa92_check.py processes|speed")
    sys.exit(0 if checks[what]() else 1)
