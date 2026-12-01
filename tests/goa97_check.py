"""GOA-97 check: reopening reads the refs folder and packed-refs once and reuses the names and shas it found.

    python3 tests/goa97_check.py files    # 60, 120, 240 turns: a reopen opens at most 2 files a branch
    python3 tests/goa97_check.py once     # 60, 120, 240 turns: each ref file and packed-refs is opened once,
                                          # with loose refs, after `git pack-refs --all` and with both mixed
    python3 tests/goa97_check.py faster   # 240 turns: a reopen takes at least 15% less CPU than before GOA-97

Files are counted by Python's own "open" audit event, so every open() and os.open() of a file in the
conversation's folder counts, whether it finds the file or not.

Exit 0 when the check holds."""
import collections
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TURNS = (60, 120, 240)
_watch = {"root": None, "opened": []}


def _audit(event, args):
    root = _watch["root"]
    if root is not None and event == "open" and args and isinstance(args[0], (str, bytes)):
        path = os.fsdecode(args[0])
        if path.startswith(root):
            _watch["opened"].append(path[len(root):])


sys.addaudithook(_audit)


def build(tmp, turns):
    """A conversation of `turns` finished requests and one still open, packed as a reopen leaves it."""
    from goa.agent import Agent
    from tests.test_pack_write import talk
    path = os.path.join(os.path.realpath(tmp), str(turns))
    t = time.time()
    talk(path, turns, open_one=True)
    Agent(path, lang="en")  # packs it
    print("built %d turns in %.1f s" % (turns, time.time() - t))
    return path


def reopen(path):
    """Open the conversation again: the agent, and how often each file under its folder was opened."""
    from goa.agent import Agent
    _watch["opened"], _watch["root"] = [], path + os.sep
    try:
        agent = Agent(path, lang="en")
    finally:
        _watch["root"] = None
    return agent, collections.Counter(_watch["opened"])


def _kinds(opened):
    """How many opens went to ref files, to packed-refs and to everything else (config, packs, objects)."""
    heads = os.path.join(".git", "refs", "heads") + os.sep
    refs = sum(n for p, n in opened.items() if p.startswith(heads))
    packed = opened.get(os.path.join(".git", "packed-refs"), 0)
    return refs, packed, sum(opened.values()) - refs - packed


def files():
    tmp = tempfile.mkdtemp(prefix="goa97-files-")
    try:
        ok = True
        for turns in TURNS:
            agent, opened = reopen(build(tmp, turns))
            branches, total = len(agent.repo.branches()), sum(opened.values())
            good = total <= 2 * branches and len(agent.open_tasks()) == 1 and agent.n == turns + 1
            print("%3d turns: %d branches, reopening opened %d files (%d ref, %d packed-refs, %d other), limit %d: %s"
                  % (turns, branches, total, *_kinds(opened), 2 * branches, "ok" if good else "FAIL"))
            ok = ok and good
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def once():
    from tests.test_pack_write import QUESTIONS
    tmp = tempfile.mkdtemp(prefix="goa97-once-")
    heads = os.path.join(".git", "refs", "heads") + os.sep
    try:
        ok = True
        for turns in TURNS:
            path = build(tmp, turns)
            for what in ("loose refs", "after git pack-refs --all", "packed and loose mixed"):
                if what.startswith("after"):
                    subprocess.run(["git", "-C", path, "pack-refs", "--all"], check=True)
                elif what.startswith("packed"):
                    agent, _ = reopen(path)
                    agent.run()  # the open request is merged: main and answers move, as loose refs
                    agent.submit(QUESTIONS[1])
                    agent.tick()  # and a new one opens
                agent, opened = reopen(path)
                on_disk = sum(len(names) for _, _, names in os.walk(os.path.join(path, heads)))
                refs, packed, _ = _kinds(opened)
                again = sorted(p for p, n in opened.items() if n > 1 and (p.startswith(heads) or p.endswith("packed-refs")))
                good = (not again and packed == 1 and refs == on_disk and len(agent.open_tasks()) == 1
                        and len(agent.repo.branches()) >= turns + 3)
                print("%3d turns, %s: %d branches, %d ref files on disk, opened %d ref files and packed-refs %d "
                      "time(s), opened more than once: %s: %s"
                      % (turns, what, len(agent.repo.branches()), on_disk, refs, packed, again or "none",
                         "ok" if good else "FAIL"))
                ok = ok and good
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def as_before():
    """Read as before GOA-97: every ref lookup opens that ref's file, and an object is tried as a loose file
    before the packs are asked."""
    from goa.gitstore import Repo
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(Repo, "_heads", lambda self: None))
    stack.enter_context(mock.patch.object(
        Repo, "_object", lambda self, sha: self._loose(sha) or self._from_pack(sha) or self._packed(sha)))
    return stack


def faster(rounds=25, least=0.15):
    from goa.agent import Agent
    tmp = tempfile.mkdtemp(prefix="goa97-faster-")
    try:
        path = build(tmp, TURNS[-1])

        def opened(before):
            with as_before() if before else contextlib.ExitStack():
                t = time.process_time()  # CPU time: the rest of the machine barely moves it
                Agent(path, lang="en")
                return time.process_time() - t

        for way in (True, False):
            opened(way)  # warm the file cache
        cpu = {True: [], False: []}
        for _ in range(rounds):
            for way in (True, False):
                cpu[way].append(opened(way))
        before, after = min(cpu[True]), min(cpu[False])
        gain = 1 - after / before
        _, files_now = reopen(path)
        with as_before():
            _, files_before = reopen(path)
        print("%d turns: reopening took %.1f ms CPU and opened %d files before, %.1f ms CPU and %d files now: "
              "%.0f%% less CPU (at least %.0f%% asked)"
              % (TURNS[-1], before * 1000, sum(files_before.values()), after * 1000, sum(files_now.values()),
                 gain * 100, least * 100))
        return gain >= least
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    checks = {"files": files, "once": once, "faster": faster}
    if what not in checks:
        sys.exit("usage: goa97_check.py files|once|faster")
    sys.exit(0 if checks[what]() else 1)
