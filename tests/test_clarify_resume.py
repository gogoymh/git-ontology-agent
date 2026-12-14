"""A clarifying question waits in git: a restarted agent still takes the next message as its reply."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa import Agent
from goa.decision import DecisionModel, LocalDecision

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
BUDGET = "Oh, keep the budget under 500,000 won"


class Unsure(DecisionModel):
    """Unsure how every follow-up relates, so GOA asks back; the reply itself is read as usual."""
    name = "test/unsure"

    def _decide(self, state, questions):
        if "clarify" in questions:
            return LocalDecision()._decide(state, questions)
        return {"relation": {"choice": "k1", "confidence": 0.5}}


class ClarifyResume(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-clarify-resume-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def agent(self) -> Agent:
        return Agent(self.dir, llm="offline", lang="en", decision=Unsure())

    def asked(self) -> Agent:
        first = self.agent()
        first.submit(TRIP)
        for _ in range(4):
            first.tick()  # every step done: only the merge is left, held by the question
        [ask] = first.submit(BUDGET)
        self.assertIn("Should I apply this", ask.text)
        return self.agent()  # the first agent is gone: only git is left

    def test_reopen_restores_the_pending_clarification(self):
        again = self.asked()
        self.assertIsNotNone(again.pending)
        self.assertEqual((again.pending["n"], again.pending["text"], again.pending["target"].branch),
                         (2, BUDGET, "req/1"))
        self.assertEqual(again.n, 2)
        self.assertEqual((again.tick(), again.run()), ([], []))
        self.assertEqual(again.repo.git("log", "--merges", "--format=%s", "main"), "")

    def test_reply_after_reopen_applies_the_original_request(self):
        again = self.asked()
        [applied] = again.submit("yes, apply it")
        self.assertEqual((applied.request, applied.relation), ("req.2", "k1"))
        self.assertTrue(applied.source.startswith("req/1@"))
        final = again.run()[-1]
        self.assertEqual(final.kind, "final")
        self.assertIn("within the ₩500,000 budget", final.text)
        self.assertIn("came from your second request", final.text)

    def test_reply_after_reopen_can_open_it_separately(self):
        again = self.asked()
        [ack] = again.submit("no, handle it separately")
        self.assertEqual((ack.request, ack.relation), ("req.2", "k3"))
        self.assertEqual(sorted(t.branch for t in again.open_tasks()), ["req/1", "req/2"])
        self.assertIsNone(again.pending)

    def test_answered_clarification_is_not_restored(self):
        again = self.asked()
        again.submit("yes, apply it")
        third = self.agent()
        self.assertIsNone(third.pending)
        self.assertEqual(third.n, 2)
        third.submit("What time is tomorrow's meeting?")  # asked back again, as a new request
        self.assertEqual(third.pending["n"], 3)
        fourth = self.agent()
        self.assertEqual((fourth.pending["n"], fourth.pending["text"]), (3, "What time is tomorrow's meeting?"))


class AskAcrossProcesses(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-clarify-ask-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") and k != "OPENROUTER_API_KEY"}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"), PYTHONPATH=str(ROOT),
                        NO_COLOR="1")

    def ask(self, *messages):
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--json", "--lang", "en", "--llm", "offline",
                            "--decision", "local", "--repo", os.path.join(self.tmp, "conv"), *messages],
                           capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return [e for e in map(json.loads, p.stdout.splitlines()) if e["type"] == "answer"]

    def test_reply_in_a_new_process_continues_the_request(self):
        first = self.ask(TRIP, "Remember to bring umbrella")
        self.assertIn("Should I apply this", first[-1]["text"])
        self.assertNotIn("final", [a["kind"] for a in first])
        second = self.ask("yes, apply it")
        self.assertEqual([(a["kind"], a["request"]) for a in second][0], ("interim", "req.2"))
        self.assertEqual(second[-1]["kind"], "final")
        self.assertIn("umbrella", second[-1]["text"].lower())


if __name__ == "__main__":
    unittest.main()
