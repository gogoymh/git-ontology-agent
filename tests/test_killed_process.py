"""A conversation goes on after its process was killed, whatever lock it left, and no lock of a living process is taken."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from goa.agent import Agent
from goa.gitstore import LOCK_STALE_S
from tests.spec_talk import Talk

ROOT = Path(__file__).resolve().parent.parent
QUOTE = "견적서: 수량 20개, 단가 15000원"
WORKER = """import sys
from goa.agent import Agent
a = Agent(sys.argv[1], lang="ko")
print("up", flush=True)
for m in ("견적서: 수량 20개, 단가 15000원", "수량을 30개로 바꿔줘", "단가를 2만원으로 바꿔줘"):
    a.submit(m); a.run()
"""


class Killed(unittest.TestCase):
    def left(self, name, mode, age=0):
        """A finished conversation with the lock file `name` in it, as a stopped process leaves one."""
        talk = Talk(self, QUOTE)
        lock = Path(talk.path, ".git", name)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("")
        os.chmod(lock, mode)
        os.utime(lock, (time.time() - age,) * 2)
        return talk, lock

    def test_a_lock_of_a_killed_goa_is_removed_and_logged(self):
        for name in ("refs/heads/main.lock", "refs/heads/answers.lock", "packed-refs.lock"):
            with self.subTest(lock=name):
                talk, lock = self.left(name, 0o600)
                if name.startswith("refs"):
                    with self.assertLogs("goa.git", "WARNING") as logs:
                        talk.say("수량을 30개로 바꿔줘")
                    self.assertIn(name, "\n".join(logs.output))
                    self.assertFalse(lock.exists())
                else:
                    talk.say("수량을 30개로 바꿔줘")
                self.assertEqual(talk.values()["invoice.total"], 495000)

    def test_the_lock_of_a_living_process_stays(self):
        talk = Talk(self, QUOTE)
        lock = Path(talk.path, ".git", "refs", "heads", "main.lock")
        holder = subprocess.Popen([sys.executable, "-c", "import os, sys, time\nos.open(sys.argv[1], os.O_CREAT | os.O_EXCL, 0o644)\n"
                                   "print('held', flush=True)\ntime.sleep(60)", str(lock)], stdout=subprocess.PIPE)
        try:
            self.assertEqual(holder.stdout.readline().strip(), b"held")
            before = talk.values()
            try:
                talk.say("수량을 30개로 바꿔줘")
            except (OSError, RuntimeError):
                pass
            self.assertTrue(lock.exists())
            self.assertEqual(talk.values(), before)
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()

    def test_an_old_lock_in_a_repository_of_someone_else_stays(self):
        folder = tempfile.TemporaryDirectory(prefix="goa-theirs-")
        self.addCleanup(folder.cleanup)
        git = ["git", "-C", folder.name, "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "init", "-q", "-b", "main", folder.name], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "theirs"], check=True)
        agent = Agent(folder.name + "/conv", lang="ko")
        repo = agent.repo
        repo._gitdir, repo.path = folder.name + "/.git", folder.name
        lock = Path(folder.name, ".git", "refs", "heads", "main.lock")
        lock.write_text("")
        os.utime(lock, (time.time() - 10 * LOCK_STALE_S,) * 2)
        self.assertFalse(repo._abandoned((0, 0, int((time.time() - 10 * LOCK_STALE_S) * 1e9), 0, 0o644)))
        self.assertTrue(lock.exists())

    def test_killed_at_any_moment(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(PYTHONPATH=str(ROOT), GOA_ENV_FILE=os.devnull)
        for ms in range(0, 200, 10):
            with self.subTest(ms=ms):
                talk = Talk(self)
                path = talk.path + "-killed"
                p = subprocess.Popen([sys.executable, "-c", WORKER, path], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                p.stdout.readline()
                time.sleep(ms / 1000)
                p.send_signal(signal.SIGKILL) if hasattr(signal, "SIGKILL") else p.kill()
                p.wait()
                p.stdout.close()
                talk.agent = Agent(path, lang="ko")
                talk.agent.run()
                v = talk.values()
                if "invoice.total" in v:
                    self.assertEqual(v["invoice.total"], {(20, 15000): 330000, (30, 15000): 495000, (30, 20000): 660000}[v["invoice.qty"], v["invoice.price"]])
                talk.say("견적서: 수량 7개, 단가 1000원")
                self.assertEqual(talk.values()["invoice.total"], 7700)


if __name__ == "__main__":
    unittest.main()
