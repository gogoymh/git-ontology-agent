"""Compare five offline CPU samples on identical reverse-ordered exact-ID chains."""
import argparse
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def measure(folder, large):
    sys.path.insert(0, str(folder))
    from goa.ontology import Claim, FINDING, State

    medians = {}
    for n in ([80, 800, 10500] if large else [80, 800]):
        state = State(Claim(f"c{i}", FINDING, depends_on=[f"c{i-1}"] if i else [])
                      for i in reversed(range(n)))
        expected = [f"c{i}" for i in range(n - 1, 0, -1)]
        samples = []
        for _ in range(5):
            start = time.process_time_ns()
            actual = state.dependents(["c0"])
            samples.append((time.process_time_ns() - start) / 1e6)
            assert actual == expected
        medians[n] = statistics.median(samples)
        if n == 10500:
            assert state.audit_dependencies() == dict(ok=True, cycles=[], redundant=[], missing=[])
            assert state.invalidate(["c10497"]) == ["c10499", "c10498"]
            assert [c.id for c in state if c.status != "confirmed"] == ["c10499", "c10498"]
    return medians


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="dc2c516")
    parser.add_argument("--baseline-folder", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.baseline_folder:
        print(json.dumps(measure(args.baseline_folder, False)))
        return
    with tempfile.TemporaryDirectory() as tmp:
        # Read the two modules needed by the graph into an isolated namespace package.
        package = Path(tmp, "goa")
        package.mkdir()
        (package / "__init__.py").touch()
        for module in ("ontology.py", "log.py"):
            (package / module).write_bytes(subprocess.check_output(
                ["git", "show", f"{args.base}:goa/{module}"], cwd=ROOT))
        base = json.loads(subprocess.check_output(
            [sys.executable, __file__, "--baseline-folder", tmp]))
    current = measure(ROOT, True)
    print("Reverse chain dependents(c0), median CPU milliseconds, five runs")
    print(args.base, base)
    print("current", current)
    assert current[800] <= base["800"] / 10


if __name__ == "__main__":
    main()
