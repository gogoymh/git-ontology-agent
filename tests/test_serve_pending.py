"""`goa serve` tells a front end about the clarifying question that waits for a reply: in `ready` after a
restart, and in `tasks` whenever it is asked or answered."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa import Agent

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
UMBRELLA = "Remember to bring umbrella"   # the local judge is unsure where this belongs, so GOA asks back
ASKED = {"n": 2, "question": "Should I apply this to the Busan trip plan in progress, or handle it separately?"}
OPEN = [{"n": 1, "title": "Busan trip plan", "branch": "req/1"}]


class ServeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-serve-pending-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "conv")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"), PYTHONPATH=str(ROOT))

    def serve(self, *messages):
        """One `goa serve` process: send the messages, close stdin, return every event it wrote."""
        p = subprocess.run([sys.executable, "-m", "goa", "serve", "--lang", "en", "--llm", "offline",
                            "--decision", "local", "--repo", self.repo],
                           input="".join(json.dumps({"type": "submit", "text": m}) + "\n" for m in messages),
                           capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return [json.loads(line) for line in p.stdout.splitlines()]

    @staticmethod
    def pendings(events):
        """The pending value of every tasks event, repeats dropped."""
        out = []
        for e in events:
            if e["type"] == "tasks" and (not out or out[-1] != e["pending"]):
                out.append(e["pending"])
        return out


class Restarted(ServeCase):
    def asked(self):
        first = Agent(self.repo, llm="offline", decision="local", lang="en")
        first.submit(TRIP)
        [ask] = first.submit(UMBRELLA)
        self.assertEqual(ask.text, ASKED["question"])
        self.assertEqual(first.pending["question"], ASKED["question"])   # the live agent keeps it too

    def test_ready_and_tasks_carry_the_pending_question(self):
        self.asked()
        events = self.serve()   # the first agent is gone: only git is left
        self.assertEqual((events[0]["type"], events[0]["pending"]), ("ready", ASKED))
        self.assertEqual(events[1], {"type": "tasks", "open": OPEN, "pending": ASKED})
        self.assertEqual(self.pendings(events), [ASKED])                 # still waiting when serve stops
        self.assertEqual([e for e in events if e["type"] == "answer"], [])   # the merge is held by the question

    def test_reply_after_restart_clears_pending_and_finishes_the_request(self):
        self.asked()
        events = self.serve("yes, apply it")
        self.assertEqual(events[0]["pending"], ASKED)
        self.assertEqual([e["n"] for e in events if e["type"] == "user"], [None])   # a reply gets no new number
        self.assertEqual(self.pendings(events), [ASKED, None])
        answers = [e for e in events if e["type"] == "answer"]
        self.assertEqual((answers[0]["request"], answers[0]["relation"]), ("req.2", "k1"))
        self.assertEqual(answers[-1]["kind"], "final")
        self.assertIn("umbrella", answers[-1]["text"].lower())
        self.assertIsNone(self.serve()[0]["pending"])                    # answered: the next start shows nothing

    def test_nothing_pending_is_null(self):
        events = self.serve()
        self.assertEqual((events[0]["type"], events[0]["pending"]), ("ready", None))
        self.assertEqual([e for e in events if e["type"] == "tasks"], [])    # idle and nothing asked: no event


class Live(ServeCase):
    def test_tasks_set_pending_when_asked_and_clear_it_on_reply(self):
        events = self.serve(TRIP, UMBRELLA, "no, handle it separately")
        self.assertIsNone(events[0]["pending"])
        self.assertEqual(self.pendings(events), [None, ASKED, None])
        self.assertEqual([e["n"] for e in events if e["type"] == "user"], [1, 2, None])
        asked = next(i for i, e in enumerate(events) if e["type"] == "tasks" and e["pending"])
        question = next(i for i, e in enumerate(events) if e["type"] == "answer" and e["text"] == ASKED["question"])
        self.assertLess(question, asked)   # the question is on screen before the prompt says it waits
        self.assertEqual(events[asked]["open"], OPEN)
        replied = next(e for e in events[asked + 1:] if e["type"] == "tasks")   # the reply opened it on its own
        self.assertEqual(([t["branch"] for t in replied["open"]], replied["pending"]), (["req/1", "req/2"], None))
        last = [e for e in events if e["type"] == "tasks"][-1]
        self.assertEqual(last, {"type": "tasks", "open": [], "pending": None})
        self.assertEqual([e["kind"] for e in events if e["type"] == "answer"][-1], "final")


if __name__ == "__main__":
    unittest.main()
