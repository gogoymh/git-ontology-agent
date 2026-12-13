"""Tests for /clear in Agent, goa serve, and goa chat."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest

from goa import cli, recent, tuning
from goa.agent import Agent
from goa.llm import make_llm
from goa.serve import serve


class TestAgentAndServeClear(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="goa-clear-")
        self.dir = self._tmp.name
        self.repo = os.path.join(self.dir, "conv")
        self._old_conv = os.environ.get("GOA_CONVERSATIONS")
        self._old_cfg = os.environ.get("GOA_CONFIG")
        os.environ["GOA_CONVERSATIONS"] = os.path.join(self.dir, "conversations.json")
        os.environ["GOA_CONFIG"] = os.path.join(self.dir, "config", "env")

    def tearDown(self) -> None:
        if self._old_conv is None:
            os.environ.pop("GOA_CONVERSATIONS", None)
        else:
            os.environ["GOA_CONVERSATIONS"] = self._old_conv
        if self._old_cfg is None:
            os.environ.pop("GOA_CONFIG", None)
        else:
            os.environ["GOA_CONFIG"] = self._old_cfg
        self._tmp.cleanup()

    def test_agent_clear_resets_state_and_archives_for_resume(self) -> None:
        agent = Agent(self.repo, llm="offline", decision="local", lang="en")
        # Save model/effort settings to verify they survive /clear.
        fake_llm = make_llm("claude-code:opus")
        fake_llm.effort = "high"
        tuning.save(agent.repo, fake_llm)

        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.submit("Remember to bring umbrella")  # triggers pending clarification
        self.assertIsNotNone(agent.pending)
        self.assertTrue(agent.open_tasks())

        archived = agent.clear()
        self.assertTrue(archived)
        self.assertTrue(os.path.isdir(archived))
        self.assertEqual(agent.n, 0)
        self.assertEqual(agent.clock, 0)
        self.assertIsNone(agent.pending)
        self.assertEqual(agent.open_tasks(), [])
        self.assertEqual(list(agent.repo.read_state("main")), [])
        self.assertEqual(agent.repo.branches("req/"), [])
        self.assertFalse(agent.repo.rev("answers"))

        # Settings survived /clear.
        with open(tuning.path(agent.repo), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved.get("claude-code"), {"model": "opus", "effort": "high"})

        # Previous conversation is listed by /resume.
        rows = recent.conversations(exclude=agent.repo.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["repo"], os.path.abspath(archived))
        self.assertEqual(rows[0]["title"], "Plan my Busan business trip next week")

        # Next request starts fresh at req.1 and merges cleanly.
        agent.submit("What time is tomorrow's meeting?")
        agent.run()
        self.assertEqual(agent.n, 1)
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])

        # Reopening the repo sees only the post-clear conversation.
        reopened = Agent(self.repo, llm="offline", decision="local", lang="en")
        self.assertEqual(reopened.n, 1)
        self.assertIsNone(reopened.pending)

    def test_agent_clear_on_empty_conversation_creates_no_archive(self) -> None:
        agent = Agent(self.repo, llm="offline", decision="local", lang="en")
        archived = agent.clear()
        self.assertEqual(archived, "")
        self.assertEqual(recent.conversations(), [])

    def test_serve_clear_command_resets_and_emits_cleared_and_tasks(self) -> None:
        lines = "\n".join([
            json.dumps({"type": "submit", "text": "Plan my Busan business trip next week"}),
            json.dumps({"type": "submit", "text": "Remember to bring umbrella"}),
            json.dumps({"type": "clear"}),
            json.dumps({"type": "submit", "text": "What time is tomorrow's meeting?"}),
        ]) + "\n"
        out = io.StringIO()
        code = serve(
            lambda on_answer, on_step: Agent(
                self.repo, llm="offline", decision="local", lang="en",
                on_answer=on_answer, on_step=on_step,
            ),
            inp=io.StringIO(lines),
            out=out,
        )
        self.assertEqual(code, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        cleared = [e for e in events if e["type"] == "cleared"]
        self.assertEqual(len(cleared), 1)
        self.assertTrue(cleared[0]["archived"])

        # After clear, the next user message is R1 (not a reply to the old pending clarification).
        clear_idx = next(i for i, e in enumerate(events) if e["type"] == "cleared")
        after_users = [e for e in events[clear_idx + 1:] if e["type"] == "user"]
        self.assertEqual(after_users[0]["n"], 1)
        self.assertEqual(after_users[0]["text"], "What time is tomorrow's meeting?")

        # Tasks event after clear reports idle with no pending clarification.
        after_tasks = [e for e in events[clear_idx + 1:] if e["type"] == "tasks"]
        self.assertTrue(any(e["open"] == [] and e["pending"] is None for e in after_tasks))

        # Archived conversation is resumable.
        rows = recent.conversations(exclude=self.repo)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["repo"], os.path.abspath(cleared[0]["archived"]))


class TestChatClear(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="goa-chat-clear-")
        self.dir = self._tmp.name
        self.repo = os.path.join(self.dir, "conv")
        self._old_conv = os.environ.get("GOA_CONVERSATIONS")
        self._old_cfg = os.environ.get("GOA_CONFIG")
        os.environ["GOA_CONVERSATIONS"] = os.path.join(self.dir, "conversations.json")
        os.environ["GOA_CONFIG"] = os.path.join(self.dir, "config", "env")

    def tearDown(self) -> None:
        if self._old_conv is None:
            os.environ.pop("GOA_CONVERSATIONS", None)
        else:
            os.environ["GOA_CONVERSATIONS"] = self._old_conv
        if self._old_cfg is None:
            os.environ.pop("GOA_CONFIG", None)
        else:
            os.environ["GOA_CONFIG"] = self._old_cfg
        self._tmp.cleanup()

    def test_chat_clear_help_refuses_extra_and_resets(self) -> None:
        old_tty = cli._TTY
        old_stdin = cli.sys.stdin
        cli._TTY = False
        buf = io.StringIO()
        try:
            cli.sys.stdin = io.StringIO(
                "/help\n"
                "/clear extra\n"
                "What time is tomorrow's meeting?\n"
                "/clear\n"
                "Plan my Busan business trip next week\n"
            )
            args = argparse.Namespace(
                cmd="chat", llm="offline", decision="local", lang="en",
                repo=self.repo, mock=False,
            )
            with contextlib.redirect_stdout(buf):
                code = cli.cmd_chat(args)
        finally:
            cli._TTY = old_tty
            cli.sys.stdin = old_stdin

        self.assertEqual(code, 0)
        out = buf.getvalue()
        self.assertIn("/clear", out)
        self.assertIn("usage: /clear (takes no arguments)", out)
        self.assertIn("conversation cleared", out)

        # The repo now starts fresh at req/1 with the post-clear request.
        reopened = Agent(self.repo, llm="offline", decision="local", lang="en")
        self.assertEqual(reopened.n, 1)
        self.assertEqual(reopened.repo.branches("req/"), ["req/1"])

        # The pre-clear conversation was archived for /resume.
        rows = recent.conversations(exclude=self.repo)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "What time is tomorrow's meeting?")


if __name__ == "__main__":
    unittest.main()
