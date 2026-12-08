"""PRE-2642: GOA reads the project's AGENTS.md by default (from the git root down to the working folder)
and includes it in online worker prompts for both sign-in CLIs and API providers, unless GOA_AGENTS_MD=0.
Routing and replies stay clean. No binary, no network."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, oauth
from goa.llm import LLM
from goa.skills import LLMSkill, agents_md_enabled, find_agents_md, load_agents_md


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-agents-md-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "cfg"),
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex")
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)


class _SpyClaude:
    def __init__(self):
        self.work_systems = []
        self.interpret_systems = []
        self.reply_systems = []

    def __call__(self, argv, stdin, timeout, cwd, env):
        system = argv[argv.index("--system-prompt") + 1]
        if system.startswith("You are the worker") and "\nNew message: " in stdin:
            self.interpret_systems.append(system)
            body = {"claims": []}
        elif system.startswith("You are the worker"):
            self.work_systems.append(system)
            body = {"done": True, "remaining": [], "claims": [
                {"id": "task.result", "type": "Finding", "value": "checked", "label": "result", "depends_on": []}]}
        else:
            self.reply_systems.append(system)
            return 0, json.dumps({"is_error": False, "result": ""}), ""
        return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""


class AgentsMdLoading(_Base):
    def test_reads_project_agents_md_by_default_for_claude_code(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("Always run unit tests before committing.\nUse Python stdlib only.\n")
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("check the project rules")
            answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertTrue(spy.work_systems)
        self.assertTrue(spy.interpret_systems)
        for sys_prompt in spy.work_systems + spy.interpret_systems:
            self.assertIn("Project instructions from AGENTS.md", sys_prompt)
            self.assertIn("Always run unit tests before committing.", sys_prompt)
            self.assertIn("Use Python stdlib only.", sys_prompt)

    def test_reads_project_agents_md_for_codex_and_api_providers(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("Keep logs in English.\n")

        # Codex receives AGENTS.md inside <instructions> on stdin.
        codex_stdins = []

        def fake_codex(argv, stdin, timeout, cwd, env):
            codex_stdins.append(stdin)
            out_file = argv[argv.index("-o") + 1]
            if "\nNew message: " in stdin:
                body = {"claims": []}
            elif "You are the worker" in stdin:
                body = {"done": True, "remaining": [], "claims": [
                    {"id": "check.ok", "type": "Finding", "value": "done", "label": "ok", "depends_on": []}]}
            else:
                body = "Done."
            with open(out_file, "w", encoding="utf-8") as out:
                out.write(body if isinstance(body, str) else json.dumps(body))
            return 0, "", ""

        with um.patch.object(oauth, "runner", fake_codex):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="codex", decision="local", lang="en")
            agent.submit("check logging rule")
            agent.run()
        work_calls = [s for s in codex_stdins if "You are the worker" in s]
        self.assertTrue(work_calls)
        for s in work_calls:
            self.assertIn("Keep logs in English.", s)

        # API-only provider (reads=False) also receives AGENTS.md while keeping workspace == "".
        api_systems = []

        class StubAPI(LLM):
            name, offline, reads = "stub-api", False, False

            def complete(self, system, prompt, schema=None, max_tokens=1024):
                api_systems.append(system)
                if schema and "done" in (schema.get("properties") or {}):
                    return json.dumps({"done": True, "remaining": [], "claims": [
                        {"id": "api.ok", "type": "Finding", "value": "ok", "label": "ok", "depends_on": []}]})
                if schema:
                    return json.dumps({"claims": []})
                return "All set."

        repo2 = os.path.join(self.tmp, "api-conv")
        os.environ["GOA_WORKSPACE"] = self.tmp
        agent2 = Agent(repo2, llm=StubAPI(), decision="local", lang="en")
        [skill] = agent2.skills
        self.assertIsInstance(skill, LLMSkill)
        self.assertEqual(skill.workspace, "")
        agent2.submit("summarize rules")
        agent2.run()
        worker_systems = [s for s in api_systems if s.startswith("You are the worker")]
        self.assertTrue(worker_systems)
        for s in worker_systems:
            self.assertIn("Keep logs in English.", s)

    def test_walks_from_git_root_to_subdirectory_in_order(self):
        # Standard .git directory
        os.makedirs(os.path.join(self.tmp, ".git"))
        sub = os.path.join(self.tmp, "packages", "app")
        os.makedirs(sub)
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("ROOT RULE")
        with open(os.path.join(sub, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("SUB RULE")
        paths, text = load_agents_md(sub)
        self.assertEqual(paths, [os.path.join(self.tmp, "AGENTS.md"), os.path.join(sub, "AGENTS.md")])
        self.assertLess(text.index("ROOT RULE"), text.index("SUB RULE"))
        self.assertIn("--- AGENTS.md ---", text)
        self.assertIn(os.path.join("packages", "app", "AGENTS.md"), text)

        # Worktree-style .git file
        wt = tempfile.mkdtemp(prefix="goa-wt-")
        self.addCleanup(shutil.rmtree, wt, True)
        with open(os.path.join(wt, ".git"), "w", encoding="utf-8") as f:
            f.write("gitdir: /somewhere\n")
        wt_sub = os.path.join(wt, "nested")
        os.makedirs(wt_sub)
        with open(os.path.join(wt, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("WORKTREE ROOT RULE")
        self.assertEqual(find_agents_md(wt_sub), [os.path.join(wt, "AGENTS.md")])

    def test_reloads_when_agents_md_changes_mid_session(self):
        agents_file = os.path.join(self.tmp, "AGENTS.md")
        with open(agents_file, "w", encoding="utf-8") as f:
            f.write("RULE V1")
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("first task")
            agent.run()
            self.assertIn("RULE V1", spy.work_systems[-1])
            with open(agents_file, "w", encoding="utf-8") as f:
                f.write("RULE V2 UPDATED")
            agent.submit("second task")
            agent.run()
        self.assertIn("RULE V2 UPDATED", spy.work_systems[-1])
        self.assertNotIn("RULE V1", spy.work_systems[-1])


class AgentsMdGuards(_Base):
    def test_goa_agents_md_0_disables_loading(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("SECRET PROJECT RULE")
        for val in ("0", "false", "no", "off", "FALSE"):
            os.environ["GOA_AGENTS_MD"] = val
            self.assertFalse(agents_md_enabled())
            self.assertEqual(load_agents_md(self.tmp), ([], ""))
        os.environ["GOA_AGENTS_MD"] = "0"
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("do work without agents md")
            agent.run()
        self.assertTrue(spy.work_systems)
        for s in spy.work_systems + spy.interpret_systems:
            self.assertNotIn("SECRET PROJECT RULE", s)
            self.assertNotIn("Project instructions from AGENTS.md", s)

    def test_non_git_folder_does_not_walk_up_to_parent_agents_md(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("PARENT RULE")
        child = os.path.join(self.tmp, "isolated")
        os.makedirs(child)
        self.assertEqual(find_agents_md(child), [])
        self.assertEqual(load_agents_md(child), ([], ""))

    def test_missing_or_empty_agents_md_is_ignored_cleanly(self):
        self.assertEqual(load_agents_md(self.tmp), ([], ""))
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("   \n\t\n  ")
        self.assertEqual(load_agents_md(self.tmp), ([], ""))
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("work with empty agents md")
            answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        for s in spy.work_systems + spy.interpret_systems:
            self.assertNotIn("Project instructions from AGENTS.md", s)

    def test_large_agents_md_is_truncated_safely(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("A" * 500)
        paths, text = load_agents_md(self.tmp, max_chars=120)
        self.assertEqual(paths, [os.path.join(self.tmp, "AGENTS.md")])
        self.assertTrue(text.endswith("\n[truncated]"))
        self.assertLessEqual(len(text), 120 + len("\n[truncated]"))

    def test_replies_are_not_polluted_by_agents_md(self):
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("WORKER ONLY RULE")
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("check replies stay clean")
            agent.run()
        self.assertTrue(spy.reply_systems)
        for s in spy.reply_systems:
            self.assertNotIn("WORKER ONLY RULE", s)
            self.assertNotIn("Project instructions from AGENTS.md", s)


if __name__ == "__main__":
    unittest.main()
