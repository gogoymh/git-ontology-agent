"""Compare first and repeated conversation lookups on identical Git objects."""
import argparse
import gc
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = {
    "timeline": {"type": "timeline"},
    "detail": {"type": "request_detail", "n": 1},
    "search": {"type": "search", "query": "old result"},
}


def measure(path):
    from goa.agent import Agent
    from goa.conversation_lookup import lookup

    results = {}
    for name, cmd in COMMANDS.items():
        agent = Agent(path, lang="en")
        times = []
        for _ in range(4):
            start = time.process_time_ns()
            value = lookup(agent, cmd)
            times.append((time.process_time_ns() - start) / 1e6)
        peaks = []
        agent = Agent(path, lang="en")
        for _ in range(2):
            gc.collect()
            tracemalloc.start()
            assert lookup(agent, cmd) == value
            peaks.append(tracemalloc.get_traced_memory()[1] / (1 << 20))
            tracemalloc.stop()
        results[name] = dict(first=times[0], cpu=statistics.median(times[1:]),
                             cold=peaks[0], warm=peaks[1], result=value)
    print(json.dumps(results))


def run(code, path):
    return json.loads(subprocess.check_output(
        [sys.executable, str(Path(__file__).resolve()), "--worker", str(code), str(path)],
        cwd=code, text=True))


def main(base):
    sys.path.insert(0, str(ROOT))
    from goa.agent import Agent

    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp) / "base"
        old.mkdir()
        archive = subprocess.check_output(["git", "archive", base, "goa"], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-"], cwd=old, input=archive, check=True)
        failures = []
        for size in (320, 3200):
            path = Path(tmp) / str(size)
            agent = Agent(str(path), lang="en")
            with agent.lock:
                for n in range(1, size + 1):
                    answer = "Old Result" if n == 1 else f"Answer {n}"
                    agent.repo.record_answer("final", answer.ljust(4096, "a"), "",
                                             {"Request": f"req.{n}"},
                                             user_text=f"Question {n}".ljust(4096, "q"))
            before, after = run(old, path), run(ROOT, path)
            if size == 320:
                small = before
            for name, a in before.items():
                b = after[name]
                assert a["result"] == b["result"], name
                if name == "timeline":
                    assert [r["n"] for r in b["result"]["rows"]] == list(range(size, size - 50, -1))
                elif name == "search":
                    assert [r["n"] for r in b["result"]["rows"]] == [1]
                else:
                    assert b["result"]["answers"][0]["text"].startswith("Old Result")
                print(size, name, flush=True)
                for key, unit in (("first", "ms"), ("cpu", "ms"), ("cold", "MiB"), ("warm", "MiB")):
                    ratio = a[key] / b[key]
                    print(f"  {key} {unit}: {a[key]:.3f} -> {b[key]:.3f} ({ratio:.2f}x)")
                    if size == 3200:
                        if key in ("cold", "warm"):
                            print(f"    320 baseline / 3200 current: {small[name][key] / b[key]:.2f}x")
                            if b[key] > small[name][key] or ratio < 10:
                                failures.append((name, key))
                        if key in ("first", "cpu") and name != "search" and ratio < 10:
                            failures.append((name, key))
        if failures:
            raise SystemExit(f"Lookup targets missed: {failures}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        sys.path.insert(0, sys.argv[2])
        measure(sys.argv[3])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--base", required=True)
        main(parser.parse_args().base)
