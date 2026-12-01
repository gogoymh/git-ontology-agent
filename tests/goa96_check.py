"""GOA-96 check: reopening tells merged `req/*` branches from open ones by walking main's history once.

    python3 tests/goa96_check.py once     # 60, 120, 240 turns: main's commits are read once, not once a branch
    python3 tests/goa96_check.py linear   # 60, 120, 240 turns: reopening takes CPU time in proportion to turns

Exit 0 when the check holds."""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TURNS = (60, 120, 240)


def build(tmp):
    """One conversation per turn count, packed as a reopen leaves it, each with one request still open."""
    from goa.agent import Agent
    from tests.test_pack_write import talk
    paths = {}
    for turns in TURNS:
        paths[turns] = os.path.join(tmp, str(turns))
        t = time.time()
        talk(paths[turns], turns, open_one=True)
        Agent(paths[turns], lang="en")  # packs it
        print("built %d turns in %.1f s" % (turns, time.time() - t))
    return paths


def once():
    from goa.agent import Agent
    from goa.gitstore import Repo
    tmp = tempfile.mkdtemp(prefix="goa96-once-")
    try:
        ok = True
        for turns, path in build(tmp).items():
            reads, inside = [0], [0]
            info, merged_into, is_ancestor = Repo._commit_info, Repo.merged_into, Repo.is_ancestor

            def counted(self, sha):
                reads[0] += inside[0] > 0
                return info(self, sha)

            def wrap(real):
                def run(*a, **k):
                    inside[0] += 1
                    try:
                        return real(*a, **k)
                    finally:
                        inside[0] -= 1
                return run

            with mock.patch.object(Repo, "_commit_info", counted), \
                    mock.patch.object(Repo, "merged_into", wrap(merged_into)), \
                    mock.patch.object(Repo, "is_ancestor", wrap(is_ancestor)):
                agent = Agent(path, lang="en")
            main = len(agent.repo._ancestors(agent.repo.rev("main")))
            branches = len([b for b in agent.repo.branches("req/") if b.split("/")[-1].isdigit()])
            good = reads[0] <= main and len(agent.open_tasks()) == 1
            print("%d turns: %d req branches, main holds %d commits, telling merged ones read %d commits, %d open: %s"
                  % (turns, branches, main, reads[0], len(agent.open_tasks()), "ok" if good else "FAIL"))
            ok = ok and good
        return ok
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def linear(rounds=15):
    from goa.agent import Agent
    tmp = tempfile.mkdtemp(prefix="goa96-linear-")
    try:
        paths = build(tmp)

        def opened(path):
            t = time.process_time()  # CPU time: the rest of the machine barely moves it
            Agent(path, lang="en")
            return time.process_time() - t

        for path in paths.values():
            opened(path)  # warm the file cache
        cpu = {turns: [] for turns in TURNS}
        for _ in range(rounds):
            for turns, path in paths.items():
                cpu[turns].append(opened(path))
        best = {turns: min(v) for turns, v in cpu.items()}
        for turns in TURNS:
            print("%3d turns: reopen %.1f ms CPU (%.3f ms a turn)" % (turns, best[turns] * 1000,
                                                                      best[turns] * 1000 / turns))
        ratios = [best[b] / best[a] for a, b in zip(TURNS, TURNS[1:])]
        whole = best[TURNS[-1]] / best[TURNS[0]]
        print("2x turns -> %s x time, 4x turns -> %.2f x time" % (", ".join("%.2f" % r for r in ratios), whole))
        # in proportion: 4x the turns take at most 4x the time; each doubling may wobble 5% (walking main once a
        # branch, as before GOA-96, took 4.7x and 2.2x)
        return whole <= 4.0 and all(r <= 2.1 for r in ratios)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    checks = {"once": once, "linear": linear}
    if what not in checks:
        sys.exit("usage: goa96_check.py once|linear")
    sys.exit(0 if checks[what]() else 1)
