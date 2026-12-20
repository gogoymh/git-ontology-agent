"""GOA-21: one writer at a time on a `.goa` conversation across processes.

Two `goa ask` runs on the same conversation used to race on its refs: one failed with
`git update-ref refs/heads/answers failed: is at ... but expected ...` and `req/1 was closed while it was being
opened`, the other hung. The conversation lock (goa/proclock.py) serializes every write; a process that comes in
second reloads what the first one wrote and answers its own request."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from goa.ontology import REQUEST, State
from goa.proclock import ConversationBusy, ProcessLock

ROOT = Path(__file__).resolve().parent.parent
MESSAGES = ("Plan my Busan business trip next week", "Plan my Daegu business trip next week")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-lock-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"), PYTHONPATH=str(ROOT),
                        NO_COLOR="1", GOA_LLM="offline", GOA_DECISION="local")

    def ask(self, folder, text, **env):
        return subprocess.Popen([sys.executable, "-m", "goa", "ask", "--lang", "en", text], cwd=folder,
                                env=dict(self.env, **env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, env=self.env)


class TwoAsksAtOnce(Base):
    def test_both_finish_with_code_0_and_main_keeps_both_requests(self):
        for round_ in range(2):  # two fresh conversations: the race showed up on the first try before the lock
            folder = os.path.join(self.tmp, f"conv{round_}")
            os.makedirs(folder)
            started = time.monotonic()
            procs = [self.ask(folder, m) for m in MESSAGES]
            outs = [p.communicate(timeout=60) for p in procs]
            self.assertLess(time.monotonic() - started, 60)
            for p, (out, err) in zip(procs, outs):
                self.assertEqual(p.returncode, 0, f"round {round_}: {err}")
                self.assertNotIn("but expected", err)
                self.assertNotIn("ERROR", err)
                self.assertIn("Agent (", out)
            repo = os.path.join(folder, ".goa")
            fsck = self.git(repo, "fsck", "--strict")
            self.assertEqual(fsck.returncode, 0, fsck.stdout + fsck.stderr)
            main = State.from_yaml(self.git(repo, "show", "main:state.yaml").stdout)
            self.assertEqual(sorted(c.id for c in main.of(REQUEST)), ["req.1", "req.2"])
            self.assertEqual(sorted(str(c.value) for c in main.of(REQUEST)), sorted(MESSAGES))
            leftover = [b for b in self.git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/req").stdout
                        .split() if b]
            for b in leftover:  # every request branch that is left is merged into main: nothing is left open
                self.assertEqual(self.git(repo, "merge-base", "--is-ancestor", b, "main").returncode, 0, b)


class Waiting(Base):
    def test_a_held_lock_ends_the_second_process_with_one_line_naming_the_holder(self):
        folder = os.path.join(self.tmp, "held")
        lock = ProcessLock(os.path.join(folder, ".goa"))
        self.assertTrue(lock.acquire())
        try:
            started = time.monotonic()
            p = self.ask(folder, MESSAGES[0], GOA_LOCK_TIMEOUT="0.5")
            out, err = p.communicate(timeout=30)
            took = time.monotonic() - started
        finally:
            lock.release()
        self.assertEqual(p.returncode, 1, err)
        self.assertLess(took, 15)
        said = [l for l in err.splitlines() if l.startswith("goa: ")]
        self.assertEqual(len(said), 1, err)
        self.assertIn("is busy: locked by pid %d" % os.getpid(), said[0])
        self.assertIn("GOA_LOCK_TIMEOUT", said[0])
        self.assertEqual(out, "")

    def test_the_second_process_waits_for_the_first_and_then_answers(self):
        folder = os.path.join(self.tmp, "wait")
        lock = ProcessLock(os.path.join(folder, ".goa"))
        lock.acquire()
        p = self.ask(folder, MESSAGES[0])
        time.sleep(0.4)  # still waiting: nothing written yet
        self.assertIsNone(p.poll())
        self.assertFalse(os.path.isdir(os.path.join(folder, ".goa", ".git")))
        lock.release()
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("Agent (final)", out)

    def test_a_killed_holder_leaves_no_lock_behind(self):
        folder = os.path.join(self.tmp, "killed", ".goa")
        holder = subprocess.Popen([sys.executable, "-c", "import sys,time; from goa.proclock import ProcessLock;"
                                   "ProcessLock(sys.argv[1]).acquire(); print('held', flush=True); time.sleep(60)",
                                   folder], env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        mine = ProcessLock(folder)
        old = os.environ.get("GOA_LOCK_TIMEOUT")
        os.environ["GOA_LOCK_TIMEOUT"] = "0.2"
        try:
            with self.assertRaises(ConversationBusy):
                mine.acquire()
            os.kill(holder.pid, signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
            holder.wait(timeout=10)
            holder.stdout.close()
            os.environ["GOA_LOCK_TIMEOUT"] = "10"
            started = time.monotonic()
            self.assertTrue(mine.acquire())
            self.assertLess(time.monotonic() - started, 2)
            mine.release()
        finally:
            if old is None:
                os.environ.pop("GOA_LOCK_TIMEOUT", None)
            else:
                os.environ["GOA_LOCK_TIMEOUT"] = old

    def test_lock_is_counted_across_threads_of_one_process(self):
        lock = ProcessLock(os.path.join(self.tmp, "count"))
        self.assertTrue(lock.acquire())
        self.assertFalse(lock.acquire())  # a second holder in this process does not wait for itself
        lock.release()
        self.assertTrue(lock.held)
        lock.release()
        self.assertFalse(lock.held)


class Reload(Base):
    def test_an_agent_sees_what_another_process_wrote_before_it_writes(self):
        from goa.agent import Agent
        folder = os.path.join(self.tmp, "reload")
        os.makedirs(folder)
        repo = os.path.join(folder, ".goa")
        agent = Agent(repo, llm="offline", decision="local", lang="en")
        p = self.ask(folder, MESSAGES[0])  # another process opens and finishes req.1 meanwhile
        _, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        agent.submit("What time is tomorrow's meeting?")
        agent.run()
        main = State.from_yaml(self.git(repo, "show", "main:state.yaml").stdout)
        self.assertEqual(sorted(c.id for c in main.of(REQUEST)), ["req.1", "req.2"])
        self.assertEqual(main.get("req.2").value, "What time is tomorrow's meeting?")


if __name__ == "__main__":
    unittest.main()
