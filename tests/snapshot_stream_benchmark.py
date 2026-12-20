"""Measure snapshot audits offline: python3 -m tests.snapshot_stream_benchmark."""
import argparse
import tempfile
import time
import tracemalloc

from goa.gitstore import Repo
from goa.ontology import Claim, State
from goa.snapshot_audit import safety_snapshots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true",
                        help="measure the legacy audit without enforcing the new schema or memory limit")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as path:
        repo = Repo(path)
        repo.ensure_main()
        commits = []
        for i in range(400):
            value = f"{i:04d}" + "x" * (256 * 1024 - 4)
            state = State([Claim("finding", "Finding", value=value)])
            commits.append(repo.commit_state("main", state, f"snapshot {i}", {}))

        for count in (40, 400):
            tracemalloc.start()
            started = time.perf_counter()
            try:
                rows = safety_snapshots(repo, ["main"], count)
                elapsed = time.perf_counter() - started
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            print(f"{count:3d} snapshots: {peak / 2**20:6.2f} MiB, {elapsed:.3f} s", flush=True)
            expected = dict(ref="main", ok=True, semantic_conflicts=[],
                            assumptions=dict(ok=True, low_confidence=[], unattributed=[],
                                             missing_required=[], counterfactual_impact={}),
                            unresolved=dict(invalid=[], in_progress=[], conflicts=[], unverified=[]))
            if not args.baseline:
                expected.update(missing=[], cycles=[], stale=[])
            expected_rows = [dict(expected, sha=sha, short=repo.short(sha))
                             for sha in reversed(commits[-count:])]
            if rows != expected_rows:
                mismatch = next((i for i, (row, want) in enumerate(zip(rows, expected_rows))
                                 if row != want), None)
                raise SystemExit(f"Unexpected audit result: {len(rows)} rows, first mismatch at {mismatch}")
        if not args.baseline and peak >= 20 * 2**20:
            raise SystemExit("Peak must be below 20 MiB at 400 snapshots")


if __name__ == "__main__":
    main()
