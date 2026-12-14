"""Tests for GOA-128 improvements: clarify safety, MCP goa_state/pending, and chat/trailer fixes."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from goa import Agent, cli
from goa.decision import DecisionModel, LocalDecision

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
BUDGET = "Oh, keep the budget under 500,000 won"
UMBRELLA = "Remember to bring umbrella"


class FlakyClarify(DecisionModel):
    """Fails once on clarify, returns low confidence once, then delegates to LocalDecision."""
    name = "test/flaky-clarify"

    def __init__(self, fail_clarify=False, low_conf=False):
        self.fail_clarify = fail_clarify
        self.low_conf = low_conf

    def _decide(self, state, questions):
        if "clarify" in questions:
            if self.fail_clarify:
                self.fail_clarify = False
                raise RuntimeError("decision provider down")
            if self.low_conf:
                self.low_conf = False
                return {"clarify": {"choice": "k1", "confidence": 0.5}}
            return LocalDecision()._decide(state, questions)
        return {"relation": {"choice": "k1", "confidence": 0.5}}


class ClarifySafety(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-clarify-safety-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_ambiguous_clarify_reply_reasks_and_keeps_pending(self):
        agent = Agent(self.dir, llm="offline", decision="local", lang="en")
        agent.submit(TRIP)
        for _ in range(4):
            agent.tick()
        [ask] = agent.submit(UMBRELLA)
        self.assertIn("Should I apply this", ask.text)
        self.assertIsNotNone(agent.pending)

        # Ambiguous reply matches neither yes nor separate -> LocalDecision gives 0.5 < 0.8 -> re-asks.
        [reask] = agent.submit("hmm, not sure")
        self.assertIn("Should I apply this", reask.text)
        self.assertIsNotNone(agent.pending)
        self.assertEqual((agent.pending["n"], agent.pending["text"]), (2, UMBRELLA))

        # Reopening from git still restores the original pending request text and number.
        reopened = Agent(self.dir, llm="offline", decision="local", lang="en")
        self.assertIsNotNone(reopened.pending)
        self.assertEqual((reopened.pending["n"], reopened.pending["text"]), (2, UMBRELLA))

        # A clear reply now applies the original request and merges cleanly.
        [applied] = reopened.submit("yes, apply it")
        self.assertEqual((applied.request, applied.relation), ("req.2", "k1"))
        self.assertIsNone(reopened.pending)
        final = reopened.run()[-1]
        self.assertEqual(final.kind, "final")
        self.assertIn("umbrella", final.text.lower())

    def test_low_confidence_decision_model_reasks_instead_of_guessing(self):
        decision = FlakyClarify(low_conf=True)
        agent = Agent(self.dir, llm="offline", decision=decision, lang="en")
        agent.submit(TRIP)
        agent.submit(BUDGET)
        self.assertIsNotNone(agent.pending)

        [reask] = agent.submit("maybe apply")
        self.assertIn("Should I apply this", reask.text)
        self.assertIsNotNone(agent.pending)
        self.assertEqual(agent.pending["text"], BUDGET)

        [applied] = agent.submit("yes, apply it")
        self.assertEqual((applied.request, applied.relation), ("req.2", "k1"))
        self.assertIsNone(agent.pending)

    def test_provider_error_during_clarify_preserves_pending(self):
        decision = FlakyClarify(fail_clarify=True)
        agent = Agent(self.dir, llm="offline", decision=decision, lang="en")
        agent.submit(TRIP)
        agent.submit(BUDGET)
        self.assertIsNotNone(agent.pending)

        with self.assertRaisesRegex(RuntimeError, "decision provider down"):
            agent.submit("yes, apply it")
        # Pending clarification must survive in memory so the next retry answers it.
        self.assertIsNotNone(agent.pending)
        self.assertEqual((agent.pending["n"], agent.pending["text"]), (2, BUDGET))

        [applied] = agent.submit("yes, apply it")
        self.assertEqual((applied.request, applied.relation), ("req.2", "k1"))
        self.assertIsNone(agent.pending)


class MCPState(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="goa-mcp-state-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "conversation"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=str(self.tmp / "config"), GOA_LOG="info",
                        PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")

    def exchange(self, messages):
        argv = [sys.executable, "-m", "goa", "mcp", "--repo", str(self.repo),
                "--llm", "offline", "--decision", "local", "--lang", "en"]
        payload = b"\n".join(json.dumps(m).encode("utf-8") for m in messages) + b"\n"
        proc = subprocess.run(argv, input=payload, capture_output=True, cwd=self.tmp, env=self.env, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def handshake(self):
        return [
            {"jsonrpc": "2.0", "id": "init", "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "goa-test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
        ]

    def call(self, req_id, name, **arguments):
        return {"jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                "params": {"name": name, "arguments": arguments}}

    def data(self, reply):
        res = reply["result"]
        self.assertFalse(res.get("isError"), res)
        return res["structuredContent"]

    def test_goa_state_reads_main_open_branch_and_pending(self):
        _, ask_r, main_r, branch_r = self.exchange([
            *self.handshake(),
            self.call(1, "goa_ask", messages=[TRIP, UMBRELLA]),
            self.call(2, "goa_state"),
            self.call(3, "goa_state", ref="req/1"),
        ])
        asked = self.data(ask_r)
        self.assertTrue(asked["needs_clarification"])
        self.assertEqual(asked["pending"]["n"], 2)
        self.assertIn("Should I apply this", asked["pending"]["question"])

        main_st = self.data(main_r)
        self.assertEqual(main_st["ref"], "main")
        self.assertEqual(main_st["branches"]["open"], ["req/1"])
        self.assertEqual(main_st["policy"]["relation_confidence"], 0.8)
        self.assertEqual(main_st["pending"]["n"], 2)

        br_st = self.data(branch_r)
        self.assertEqual(br_st["ref"], "req/1")
        by_id = {c["id"]: c for c in br_st["claims"]}
        self.assertEqual(by_id["trip.city"]["value"], "Busan")

        # Answering the clarification in a fresh MCP process clears pending and merges req/1 into main.
        _, done_r, after_r = self.exchange([
            *self.handshake(),
            self.call(1, "goa_ask", messages=["yes, apply it"]),
            self.call(2, "goa_state"),
        ])
        done = self.data(done_r)
        self.assertFalse(done["needs_clarification"])
        self.assertIsNone(done["pending"])
        self.assertFalse(done["in_progress"])

        after = self.data(after_r)
        self.assertIsNone(after["pending"])
        self.assertEqual(after["branches"]["open"], [])
        self.assertEqual(after["branches"]["merged"], ["req/1"])
        self.assertTrue(any(c["id"] == "plan.hotel" and c["status"] == "confirmed" for c in after["claims"]))

    def test_goa_state_rejects_invalid_and_unknown_refs(self):
        _, bad_flag, missing, extra, ok = self.exchange([
            *self.handshake(),
            self.call(1, "goa_state", ref="--all"),
            self.call(2, "goa_state", ref="req/999"),
            self.call(3, "goa_state", ref="main", bogus=1),
            self.call(4, "goa_state"),
        ])
        for reply in (bad_flag, missing, extra):
            self.assertTrue(reply["result"].get("isError"), reply)
        self.assertEqual(self.data(ok)["ref"], "main")


class ChatAndTrailers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-chat-trailers-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_chat_survives_submit_error_and_handles_next_line(self):
        real_submit = Agent.submit
        calls = []

        def flaky_submit(agent_self, text):
            calls.append(text.strip())
            if len(calls) == 1:
                raise RuntimeError("transient provider outage")
            return real_submit(agent_self, text)

        args = type("Args", (), {"repo": self.dir, "llm": "offline", "decision": "local", "lang": "en"})()
        inp = io.StringIO("First message that fails\nWhat time is tomorrow's meeting?\n")
        out = io.StringIO()
        with mock.patch.object(Agent, "submit", flaky_submit), \
             mock.patch.object(sys, "stdin", inp), \
             contextlib.redirect_stdout(out):
            code = cli._chat(args)
        self.assertEqual(code, 0)
        self.assertEqual(calls, ["First message that fails", "What time is tomorrow's meeting?"])
        text = out.getvalue()
        self.assertIn("error: transient provider outage", text)
        self.assertIn("Agent (interim)", text)

    def test_final_request_trailer_sorted_numerically_past_ten(self):
        agent = Agent(self.dir, llm="offline", decision="local", lang="en")
        agent.submit(TRIP)
        # Advance request numbering to req.10 while req/1 stays open.
        for _ in range(8):
            agent.submit("How far along are you?")
        agent.submit(BUDGET)  # req.10 supplements req.1
        final = agent.run()[-1]
        self.assertEqual(final.kind, "final")
        self.assertEqual(final.request, "req.1, req.10")
        body = agent.repo.message(final.commit)
        self.assertIn("Request: req.1, req.10", body)

        # Also verify when req.2 and req.10 are both on the same root task.
        repo2 = os.path.join(self.dir, "conv2")
        agent2 = Agent(repo2, llm="offline", decision="local", lang="en")
        agent2.submit(TRIP)                           # req.1
        agent2.submit("Oh, keep the budget under 600,000 won")  # req.2
        for _ in range(7):
            agent2.submit("How far along are you?")   # req.3 .. req.9
        agent2.submit(BUDGET)                         # req.10
        final2 = agent2.run()[-1]
        self.assertEqual(final2.request, "req.1, req.2, req.10")
        self.assertIn("Request: req.1, req.2, req.10", agent2.repo.message(final2.commit))


if __name__ == "__main__":
    unittest.main()
