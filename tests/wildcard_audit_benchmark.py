"""Run with python3 -m tests.wildcard_audit_benchmark from the repository root."""
import io
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
import zipfile


def measure(size):
    from goa.ontology import Claim, FINDING, State
    state = State([Claim(f"src.{i}", FINDING) for i in range(size)] +
                  [Claim(f"out.{i}", FINDING, depends_on=["src.*"]) for i in range(size)])
    samples = []
    for _ in range(5):
        start = time.process_time()
        report = state.audit_dependencies(include_redundant=False)
        samples.append(time.process_time() - start)
        assert report == dict(ok=True, missing=[], cycles=[])
    tracemalloc.start()
    state.audit_dependencies(include_redundant=False)
    peak = tracemalloc.get_traced_memory()[1]
    print(json.dumps([statistics.median(samples), peak]))


def compare():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as directory:
        archive = subprocess.check_output(["git", "archive", "--format=zip", "d260a5c", "goa"],
                                          cwd=root)
        with zipfile.ZipFile(io.BytesIO(archive)) as baseline:
            baseline.extractall(directory)
        times = []
        for folder, size in [(directory, 1000), (root, 1000), (root, 10000)]:
            output = subprocess.check_output([sys.executable, __file__, str(size)],
                                            env=dict(os.environ, PYTHONPATH=str(folder)))
            cpu, peak = json.loads(output)
            times.append(cpu)
            print(f"{'baseline' if folder == directory else 'current'} n={size}: "
                  f"{cpu:.6f}s CPU, {peak} peak traced bytes")
        print(f"speedup: {times[0] / times[1]:.2f}x")
        return int(times[1] * 10 > times[0] or times[2] > times[0])


if __name__ == "__main__":
    if len(sys.argv) == 2:
        measure(int(sys.argv[1]))
    else:
        sys.exit(compare())
