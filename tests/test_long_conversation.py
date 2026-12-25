"""A long conversation takes no more memory with every correction, and hardly more time."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = """import gc, json, os, subprocess, sys, time
from goa.agent import Agent
a = Agent(sys.argv[1], lang="ko")
a.submit("견적서: 수량 20개, 단가 15000원"); a.run()
took, held = [], {}
for i in range(1, 151):
    t = time.process_time()
    a.submit(f"수량을 {20 + i % 50}개로 바꿔줘"); a.run()
    took.append(time.process_time() - t)
    if i in (20, 150):
        gc.collect(); held[i] = int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())]))
v = {c.id: c.value for c in a.repo.read_state("main")}
print(json.dumps({"mb": (held[150] - held[20]) / 1024, "first": sorted(took[:20])[10], "last": sorted(took[-20:])[10], "total": v["invoice.total"]}))
"""


@unittest.skipIf(os.name == "nt", "ps tells the memory")
class Long(unittest.TestCase):
    def test_a_hundred_and_fifty_corrections(self):
        folder = tempfile.TemporaryDirectory(prefix="goa-long-")
        self.addCleanup(folder.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(PYTHONPATH=str(ROOT), GOA_ENV_FILE=os.devnull)
        p = subprocess.run([sys.executable, "-c", RUN, folder.name + "/c"], env=env, capture_output=True, text=True, timeout=150)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        got = json.loads(p.stdout)
        self.assertEqual(got["total"], 330000)
        self.assertLessEqual(got["mb"], 20)
        self.assertLess(got["last"], got["first"] * 6 + 0.05, got)  # state.yaml grows by two lines a correction, no more


if __name__ == "__main__":
    unittest.main()
