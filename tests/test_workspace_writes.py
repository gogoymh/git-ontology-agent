"""PRE-2313: GOA answered "I can't change files or run commands here" and treated every message as a new
conversation. A work step now reads and writes the user's working folder (claude-code: Read, Glob, Grep, Edit,
Write, Bash; codex: workspace-write sandbox), and every work step and reply of a follow-up carries the earlier
turns of the conversation, read from git. Routing, judging and replies stay toolless. No binary, no network."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, oauth
from goa.llm import make_llm
from goa.skills import LLMSkill

STEP = {"done": True, "claims": [], "remaining": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-ws-write-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "cfg"),
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex",
                   GOA_DEFAULT_MCP="0")
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.calls = []


class Tools(Base):
    def test_claude_code_work_step_may_read_write_and_run_in_the_folder(self):
        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd, "timeout": timeout})
            return 0, json.dumps({"is_error": False, "result": "{}", "structured_output": STEP}), ""
        with um.patch.object(oauth, "runner", run):
            llm = make_llm("claude-code")
            llm.work("sys", "p", {"type": "object"}, 1500, self.tmp)
            llm.complete("sys", "route this")
        work, plain = self.calls
        argv = work["argv"]
        self.assertEqual(work["cwd"], self.tmp)
        expected = "Read,Glob,Grep,WebFetch,WebSearch,Edit,Write,NotebookEdit,Bash,Agent"
        self.assertEqual(argv[argv.index("--tools") + 1], expected)
        self.assertEqual(argv[argv.index("--allowedTools") + 1], expected)
        self.assertGreater(work["timeout"], plain["timeout"])   # editing and running take longer than a reply
        self.assertEqual(plain["argv"][plain["argv"].index("--tools") + 1], "")   # routing and replies: no tools
        self.assertNotEqual(plain["cwd"], self.tmp)
        self.assertNotIn("--allowedTools", plain["argv"])

    def test_codex_work_step_writes_in_the_folder_and_other_calls_stay_read_only(self):
        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd})
            with open(argv[argv.index("-o") + 1], "w", encoding="utf-8") as f:
                f.write(json.dumps(STEP))
            return 0, "", ""
        with um.patch.object(oauth, "runner", run):
            llm = make_llm("codex")
            llm.work("sys", "p", {"type": "object"}, 1500, self.tmp)
            llm.complete("sys", "route this")
        work, plain = self.calls
        self.assertEqual(work["cwd"], self.tmp)
        self.assertEqual(work["argv"][work["argv"].index("--sandbox") + 1], "workspace-write")
        self.assertEqual(plain["argv"][plain["argv"].index("--sandbox") + 1], "read-only")

    def test_goa_write_0_keeps_the_folder_read_only(self):
        os.environ["GOA_WRITE"] = "0"
        self.assertFalse(oauth.writes())
        argv = make_llm("claude-code").command("sys", None, self.tmp)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep,WebFetch,WebSearch")
        self.assertIn("read-only", make_llm("codex").command("o", "", oauth.writes()))


class FakeModel:
    """A stand-in for `claude -p`: a work step that may Write creates the file the request names in its folder."""

    def __init__(self, test):
        self.test, self.steps, self.systems, self.replies = test, [], [], []

    def __call__(self, argv, stdin, timeout, cwd, env):
        system = argv[argv.index("--system-prompt") + 1]
        tools = argv[argv.index("--tools") + 1].split(",")
        if system.startswith("You are the worker") and "\nNew message: " in stdin:
            body = {"claims": []}
        elif system.startswith("You are the worker"):
            self.steps.append(stdin)
            self.systems.append(system)
            name = "hello.txt" if "hello" in stdin.split("Requests:", 1)[-1] else "notes.txt"
            if "Write" in tools:
                with open(os.path.join(cwd, name), "w", encoding="utf-8") as f:
                    f.write("hi\n")
            body = {"done": True, "remaining": [], "claims": [
                {"id": f"files.{name.split('.')[0]}", "type": "Finding", "value": name, "label": "changed file",
                 "depends_on": []}]}
        else:   # a reply: the facts go in; an empty text falls back to the template, which shows what they held
            self.replies.append(stdin)
            return 0, json.dumps({"is_error": False, "result": ""}), ""
        return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""


class Writes(Base):
    def test_asked_to_create_a_file_the_agent_writes_it_and_names_it(self):
        model = FakeModel(self)
        with um.patch.object(oauth, "runner", model):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            [skill] = agent.skills
            self.assertIsInstance(skill, LLMSkill)
            agent.submit("create hello.txt with a greeting")
            answers = agent.run()
        with open(os.path.join(self.tmp, "hello.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "hi\n")
        self.assertEqual(answers[-1].kind, "final")
        self.assertIn("hello.txt", answers[-1].text)
        self.assertIn("change it (Edit, Write, NotebookEdit) and run commands there (Bash)", model.systems[0])
        self.assertIn(self.tmp, model.systems[0])


class MultiTurn(Base):
    def test_a_follow_up_is_worked_on_and_answered_with_the_earlier_turns(self):
        model = FakeModel(self)
        repo = os.path.join(self.tmp, ".goa")
        with um.patch.object(oauth, "runner", model):
            agent = Agent(repo, llm="claude-code", decision="local", lang="en")
            agent.submit("create hello.txt with a greeting")
            first = agent.run()[-1].text
            steps_before = len(model.steps)
            self.assertNotIn("Conversation so far", model.steps[0])   # the first turn has nothing before it
            agent.submit("now put that in notes too")
            agent.run()
        follow = model.steps[steps_before]
        self.assertIn("Conversation so far", follow)
        self.assertIn("User (req.1): create hello.txt with a greeting", follow)
        self.assertIn(f"Agent (req.1): {first}", follow)
        self.assertIn("The latest request is req.2", follow)
        self.assertNotIn("now put that in notes too", follow.split("Requests:", 1)[0])  # never its own context
        facts = json.loads(model.replies[-1])
        self.assertEqual(facts["kind"], "final")
        self.assertIn("create hello.txt with a greeting", facts["conversation"])
        self.assertIn(first, facts["conversation"])

    def test_the_context_survives_a_restart(self):
        model = FakeModel(self)
        repo = os.path.join(self.tmp, ".goa")
        with um.patch.object(oauth, "runner", model):
            agent = Agent(repo, llm="claude-code", decision="local", lang="en")
            agent.submit("create hello.txt with a greeting")
            agent.run()
            again = Agent(repo, llm="claude-code", decision="local", lang="en")
            text = again.conversation(again.n + 1)
        self.assertIn("User (req.1): create hello.txt with a greeting", text)
        self.assertIn("Agent (req.1):", text)
        self.assertEqual(again.conversation(1), "")


if __name__ == "__main__":
    unittest.main()
