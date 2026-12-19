"""Measure audit CPU time separately from state construction."""
import sys
from pathlib import Path
from statistics import median
from time import process_time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goa.ontology import Claim, FINDING, State


def measure(count):
    claims = []
    for i in range(count // 2):
        leaf = f"leaf.{i}"
        claims.append(Claim(leaf, FINDING))
        parents = [leaf]
        if i:
            parents.append(f"chain.{i-1}")
        claims.append(Claim(f"chain.{i}", FINDING, depends_on=parents))
    state = State(claims)
    samples = []
    for _ in range(3):
        start = process_time()
        report = state.audit_dependencies()
        samples.append(process_time() - start)
        if report != dict(ok=True, missing=[], redundant=[], cycles=[]):
            raise AssertionError(report)
    return median(samples)


if __name__ == "__main__":
    for size, limit in [(8000, 0.249802), (80000, 2.49802)]:
        elapsed = measure(size)
        print(f"{size} claims: median audit CPU {elapsed:.5f}s (budget {limit}s)")
        if elapsed > limit:
            raise SystemExit(1)
