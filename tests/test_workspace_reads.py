"""PRE-2294: asked "explain this repo", a sign-in worker (claude-code, codex) answered that it had no tool to
read files. A work step may now read the user's working folder (the folder that holds `.goa`) with
read-only tools; routing, judging and replies stay toolless in an empty folder. No binary, no network.
Since PRE-2313 a work step also writes unless GOA_WRITE=0: these tests keep the read-only mode it falls back to
(tests/test_workspace_writes.py covers writing)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, mock, oauth
from goa.llm import make_llm
from goa.skills import LLMSkill, workspace

STEP = {"done": True, "claims": [{"id": "repo.purpose", "type": "Finding", "value": "A git-backed agent (README.md)",
                                  "label": "Purpose", "depends_on": []}], "remaining": []}


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-ws-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "cfg"),
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex",
                   GOA_WRITE="0", GOA_DEFAULT_MCP="0")
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.calls = []

    def test_folder_that_holds_dot_goa_is_the_workspace(self):
        self.assertEqual(workspace(os.path.join(self.tmp, ".goa")), self.tmp)
        self.assertEqual(workspace(os.path.join(self.tmp, "conv")), "")   # a temp conversation repo reads nothing
        os.environ["GOA_WORKSPACE"] = self.tmp
        self.assertEqual(workspace(os.path.join(self.tmp, "conv")), self.tmp)

    def test_claude_code_work_step_reads_the_folder_with_read_only_tools(self):
        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd})
            return 0, json.dumps({"is_error": False, "result": "{}", "structured_output": STEP}), ""
        with um.patch.object(oauth, "runner", run):
            llm = make_llm("claude-code")
            self.assertEqual(llm.work("sys", "p", {"type": "object"}, 1500, self.tmp), STEP)
            llm.complete("sys", "route this")
        work, plain = self.calls
        argv = work["argv"]
        self.assertEqual(work["cwd"], self.tmp)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep,WebFetch,WebSearch")
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "Read,Glob,Grep,WebFetch,WebSearch")
        for banned in ("Bash", "Edit", "Write", "NotebookEdit", "Agent"):
            self.assertNotIn(banned, " ".join(argv))
        self.assertEqual(plain["argv"][plain["argv"].index("--tools") + 1], "")   # a non-work call stays toolless
        self.assertNotEqual(plain["cwd"], self.tmp)
        self.assertNotIn("--allowedTools", plain["argv"])

    def test_codex_work_step_runs_read_only_in_the_folder(self):
        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd})
            with open(argv[argv.index("-o") + 1], "w", encoding="utf-8") as f:
                f.write(json.dumps(STEP))
            return 0, "", ""
        with um.patch.object(oauth, "runner", run):
            self.assertEqual(make_llm("codex").work("sys", "p", {"type": "object"}, 1500, self.tmp), STEP)
        [c] = self.calls
        self.assertEqual(c["cwd"], self.tmp)
        self.assertEqual(c["argv"][c["argv"].index("--sandbox") + 1], "read-only")

    def test_agent_asked_about_the_repo_reads_it_in_the_work_step_only(self):
        with open(os.path.join(self.tmp, "README.md"), "w") as f:
            f.write("# demo\n")
        calls = []
        with mock.session():
            orig = oauth.runner

            def spy(argv, stdin, timeout, cwd, env):
                calls.append((argv, cwd))
                return orig(argv, stdin, timeout, cwd, env)
            with um.patch.object(oauth, "runner", spy):
                agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="ko")
                [skill] = agent.skills
                self.assertIsInstance(skill, LLMSkill)
                self.assertEqual(skill.workspace, self.tmp)
                agent.submit("이 레포에 대해서 설명해봐")
                answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        reads = [(a, c) for a, c in calls if a[a.index("--tools") + 1]]
        self.assertTrue(reads, "no work step read the folder")
        for argv, cwd in reads:
            system = argv[argv.index("--system-prompt") + 1]
            self.assertEqual(cwd, self.tmp)
            self.assertIn(self.tmp, system)
            self.assertIn("Never ask the user to paste files", system)
        toolless = [c for a, c in calls if not a[a.index("--tools") + 1]]
        self.assertTrue(toolless and all(c != self.tmp for c in toolless))   # replies stay in an empty folder

    def test_api_providers_and_temp_repos_read_nothing(self):
        class Plain:
            name, offline = "plain", False
        self.assertEqual(LLMSkill(Plain(), "en", self.tmp).workspace, "")
        self.assertEqual(LLMSkill(make_llm("claude-code"), "en", "").workspace, "")


if __name__ == "__main__":
    unittest.main()
