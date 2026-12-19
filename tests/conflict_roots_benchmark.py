"""Measure only held() on an identical chain in the parent and working revisions."""
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def measure(n):
    from goa.ontology import Claim, State, DECISION, CONFLICT
    state = State(Claim(f"d.{i}", DECISION, status=CONFLICT, alternatives=[1, 2],
                        depends_on=[f"d.{i-1}"] if i else []) for i in range(n))
    samples = []
    for _ in range(3):
        start = time.process_time()
        roots = state.held()
        samples.append(time.process_time() - start)
        assert [c.id for c in roots] == ["d.0"]
    return statistics.median(samples)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.path.insert(0, sys.argv[1])
        print(measure(1000))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp, "goa")
            package.mkdir()
            # Keep the comparison reproducible after this change is merged.
            (package / "__init__.py").touch()
            for name in ("ontology.py", "log.py"):
                (package / name).write_bytes(subprocess.check_output(
                    ["git", "show", "58e1c85498b7db6d9ff25a6cfc11faabd7c24d41:goa/" + name]))
            before = float(subprocess.check_output([sys.executable, __file__, tmp]))
        small, large = measure(1000), measure(10000)
        print(f"held() CPU median: parent 1000={before:.6f}s, 1000={small:.6f}s, 10000={large:.6f}s")
        assert small <= before / 10 and large <= before
