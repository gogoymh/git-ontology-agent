"""Checks the benchmark baseline tests in a --depth 1 clone, and that CI's test job fetches full history (not a unittest module).

    python3 tests/shallow_clone_check.py   # clones HEAD, so commit first
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
job = re.search(r"^  test:\n(.*?)(?=^  \S|\Z)", ci, re.M | re.S).group(1)
if not re.search(r"^\s*fetch-depth: 0\b", job, re.M):
    sys.exit("shallow_clone_check: CI test job does not set fetch-depth: 0")

with tempfile.TemporaryDirectory(prefix="goa-shallow-") as tmp:
    clone = Path(tmp) / "repo"
    subprocess.run(["git", "clone", "-q", "--depth", "1", ROOT.as_uri(), str(clone)], check=True)
    res = subprocess.run(
        [sys.executable, "-m", "unittest", "-v", "tests.test_benchmark.BaselineRecordTest.test_baseline_file_metadata_and_schema",
         "tests.test_benchmark.BaselineRecordTest.test_baseline_base_commit_is_in_history"],
        cwd=clone, capture_output=True, text=True,
    )
    if res.returncode or "shallow clone" not in res.stderr:
        sys.exit("shallow_clone_check: depth-1 clone:\n%s" % res.stderr)
print("ok shallow clone: baseline tests pass, history lookup skipped; CI test job fetches full history")
