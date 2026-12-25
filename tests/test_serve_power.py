"""Power commands over `goa serve`: status, branches, diff, stop, policy, and state."""
import io
import json
import shutil
import tempfile
import threading
import unittest

from goa.agent import Agent
from goa.serve import Server


class ServePowerCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-power-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _run_server(self, agent: Agent, commands, work_after=None):
        """Every event of one server run. With `work_after`, a command type, the worker takes no step before such a
        command was handled: which of the two threads is faster must not decide what the command finds open."""
        inp = io.StringIO("".join(json.dumps(c) + "\n" for c in commands) + json.dumps({"type": "quit"}) + "\n")
        out = io.StringIO()
        srv = Server(lambda on_answer, on_step: agent, inp, out)
        # Attach callbacks just like a normal fresh agent would have
        agent.on_answer = srv.ev.answer
        agent.on_step = lambda b, s: srv.ev.emit("step", branch=b, subject=s)
        if work_after:
            handled, tick, handle = threading.Event(), agent.tick, srv.handle

            def held_tick():
                self.assertTrue(handled.wait(30), f"no {work_after} command was handled")
                return tick() if agent.busy() else []

            def noted_handle(line):
                try:
                    return handle(line)
                finally:
                    if json.loads(line)["type"] in (work_after, "quit"):
                        handled.set()

            agent.tick, srv.handle = held_tick, noted_handle
        rc = srv.run()
        if work_after:
            agent.tick = tick
        self.assertEqual(rc, 0)
        return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]

    def test_status_branches_state_diff_and_policy(self):
        agent = Agent(self.tmp + "/conv", llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.run()

        events = self._run_server(agent, [
            {"type": "status"},
            {"type": "branches"},
            {"type": "state", "ref": "main"},
            {"type": "diff", "ref": "main"},
            {"type": "policy"},
            {"type": "policy", "key": "relation_confidence", "value": 0.75},
            {"type": "policy", "key": "bad_key", "value": 0.5},
            {"type": "policy", "key": "intent_change", "value": 1.5},
        ])

        status = next(e for e in events if e["type"] == "status")
        self.assertEqual(status["llm"], "offline")
        self.assertEqual(status["requests"], 1)
        self.assertGreaterEqual(status["claims"]["confirmed"], 1)
        self.assertEqual(status["open"], [])
        self.assertEqual(status["policy"]["relation_confidence"], 0.8)

        branches = next(e for e in events if e["type"] == "branches")
        self.assertTrue(branches["main"]["sha"])
        self.assertGreaterEqual(branches["main"]["claims"], 1)
        self.assertEqual(branches["open"], [])

        state = next(e for e in events if e["type"] == "state")
        self.assertEqual(state["ref"], "main")
        self.assertTrue(any(c["id"] == "plan.hotel" for c in state["claims"]))

        diff = next(e for e in events if e["type"] == "diff")
        self.assertEqual(diff["ref"], "main")
        self.assertTrue(diff["added"] or diff["changed"])

        policies = [e for e in events if e["type"] == "policy"]
        self.assertEqual(len(policies), 2)
        self.assertEqual(policies[0]["changed"], "")
        self.assertEqual(policies[1]["changed"], "relation_confidence")
        self.assertEqual(policies[1]["policy"]["relation_confidence"], 0.75)

        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertEqual(len(errors), 2)
        self.assertIn("unknown policy key", errors[0])
        self.assertIn("between 0.0 and 1.0", errors[1])

        # Policy update persists in git after reopening the repository
        reopened = Agent(self.tmp + "/conv", llm="offline", decision="local", lang="en")
        self.assertEqual(reopened.policy["relation_confidence"], 0.75)

    def test_stop_cancels_open_branch_and_preserves_cancelled_ref(self):
        agent = Agent(self.tmp + "/conv2", llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()  # branch req/1 stays open mid-work
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/1"])

        # Inspect diff on open branch before stopping
        diff_open = agent.diff_ref("req/1")
        self.assertEqual(diff_open["ref"], "req/1")
        self.assertTrue(any(c["id"] == "plan.train" for c in diff_open["added"]))

        # Stop req/1 via serve protocol
        events = self._run_server(agent, [
            {"type": "stop", "branch": "req/99"},
            {"type": "stop", "branch": "req/1"},
            {"type": "branches"},
        ], work_after="branches")
        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertTrue(any("no open task" in m for m in errors), errors)

        stopped = next(e for e in events if e["type"] == "stopped")
        self.assertEqual(len(stopped["tasks"]), 1)
        self.assertEqual(stopped["tasks"][0]["branch"], "req/1")
        self.assertEqual(stopped["tasks"][0]["cancelled_ref"], "cancelled/req/1")

        branches = next(e for e in events if e["type"] == "branches")
        self.assertEqual(branches["open"], [])
        self.assertTrue(any(b["branch"] == "cancelled/req/1" for b in branches["cancelled"]))

    def test_cancel_protocol_alias_and_chat_slash_stop_cancel(self):
        import contextlib
        from goa import cli

        agent = Agent(self.tmp + "/conv3", llm="offline", decision="local", lang="ko")
        agent.submit("부산 출장 일정 짜줘")
        agent.tick()
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/1"])

        # Serve accepts `{"type": "cancel"}` as an alias for `{"type": "stop"}`
        events = self._run_server(agent, [{"type": "cancel"}], work_after="cancel")
        stopped = next(e for e in events if e["type"] == "stopped")
        self.assertEqual(stopped["tasks"][0]["cancelled_ref"], "cancelled/req/1")
        self.assertEqual(agent.open_tasks(), [])

        # Plain `goa chat` supports `/cancel` and `/stop`
        agent.submit("대구 출장 일정 짜줘")
        agent.tick()
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/2"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertTrue(cli._slash(agent, "/cancel"))
            self.assertTrue(cli._slash(agent, "/stop"))
        self.assertEqual(agent.open_tasks(), [])
        self.assertIn("cancelled/req/2", buf.getvalue())
        self.assertIn("no open request to stop", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
