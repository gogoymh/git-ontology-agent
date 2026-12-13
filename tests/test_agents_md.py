"""PRE-2642 / PRE-3126: GOA reads both user-wide global AGENTS.md (~/.config/goa/AGENTS.md or
GOA_GLOBAL_AGENTS_MD) and project AGENTS.md (from the git root down to the working folder) by default
into online worker system prompts for sign-in CLIs and API providers, unless GOA_AGENTS_MD=0.
Routing and replies stay clean. No binary, no network."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, oauth
from goa.llm import LLM
from goa.skills import (
    LLMSkill,
    agents_md_enabled,
    find_agents_md,
    find_all_agents_md,
    find_global_agents_md,
    global_agents_md_path,
    load_agents_md,
    load_global_agents_md,
)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-agents-md-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config_dir = os.path.join(self.tmp, "config")
        os.makedirs(self.config_dir, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.config_dir, "env"),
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


class GlobalAgentsMd(_Base):
    def test_reads_global_then_project_agents_md_in_system_prompt(self):
        global_file = os.path.join(self.config_dir, "AGENTS.md")
        with open(global_file, "w", encoding="utf-8") as f:
            f.write("GLOBAL USER MEMORY RULE\n")
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("PROJECT SPECIFIC RULE\n")
        self.assertEqual(global_agents_md_path(), os.path.abspath(global_file))
        self.assertEqual(find_global_agents_md(), [os.path.abspath(global_file)])
        self.assertEqual(load_global_agents_md(), ([os.path.abspath(global_file)], "GLOBAL USER MEMORY RULE"))

        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("check combined rules")
            answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertTrue(spy.work_systems)
        self.assertTrue(spy.interpret_systems)
        for s in spy.work_systems + spy.interpret_systems:
            self.assertIn("Global instructions from AGENTS.md", s)
            self.assertIn("GLOBAL USER MEMORY RULE", s)
            self.assertIn("Project instructions from AGENTS.md", s)
            self.assertIn("PROJECT SPECIFIC RULE", s)
            self.assertLess(s.index("GLOBAL USER MEMORY RULE"), s.index("PROJECT SPECIFIC RULE"))
        for s in spy.reply_systems:
            self.assertNotIn("GLOBAL USER MEMORY RULE", s)
            self.assertNotIn("PROJECT SPECIFIC RULE", s)

    def test_reads_global_agents_md_without_workspace_and_with_explicit_override(self):
        override = os.path.join(self.tmp, "custom-global.md")
        with open(override, "w", encoding="utf-8") as f:
            f.write("EXPLICIT GLOBAL RULE\n")
        os.environ["GOA_GLOBAL_AGENTS_MD"] = override
        self.assertEqual(global_agents_md_path(), os.path.abspath(override))

        # Standalone repo path not named `.goa` -> workspace_dir == "".
        standalone = os.path.join(self.tmp, "standalone-conv")
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(standalone, llm="claude-code", decision="local", lang="en")
            self.assertEqual(agent.workspace_dir, "")
            agent.submit("answer with global rules only")
            agent.run()
        self.assertTrue(spy.work_systems)
        for s in spy.work_systems + spy.interpret_systems:
            self.assertIn("Global instructions from AGENTS.md", s)
            self.assertIn("EXPLICIT GLOBAL RULE", s)
            self.assertNotIn("Project instructions from AGENTS.md", s)

    def test_reloads_global_agents_md_mid_session_and_respects_disable(self):
        global_file = os.path.join(self.config_dir, "AGENTS.md")
        with open(global_file, "w", encoding="utf-8") as f:
            f.write("GLOBAL V1\n")
        spy = _SpyClaude()
        with um.patch.object(oauth, "runner", spy):
            agent = Agent(os.path.join(self.tmp, ".goa"), llm="claude-code", decision="local", lang="en")
            agent.submit("first turn")
            agent.run()
            self.assertIn("GLOBAL V1", spy.work_systems[-1])

            with open(global_file, "w", encoding="utf-8") as f:
                f.write("GLOBAL V2 UPDATED\n")
            agent.submit("second turn")
            agent.run()
            self.assertIn("GLOBAL V2 UPDATED", spy.work_systems[-1])
            self.assertNotIn("GLOBAL V1", spy.work_systems[-1])

            os.environ["GOA_AGENTS_MD"] = "0"
            agent.submit("third turn disabled")
            agent.run()
            self.assertNotIn("GLOBAL V2 UPDATED", spy.work_systems[-1])
            self.assertNotIn("Global instructions from AGENTS.md", spy.work_systems[-1])

    def test_deduplicates_when_global_and_project_point_to_same_file(self):
        project_file = os.path.join(self.tmp, "AGENTS.md")
        with open(project_file, "w", encoding="utf-8") as f:
            f.write("SHARED RULE\n")
        os.environ["GOA_GLOBAL_AGENTS_MD"] = project_file
        global_paths, project_paths = find_all_agents_md(self.tmp)
        self.assertEqual(global_paths, [])
        self.assertEqual(project_paths, [os.path.abspath(project_file)])

    def test_next_step_reads_worktree_agents_md_when_folder_is_given(self):
        wt = os.path.join(self.tmp, "worktree")
        os.makedirs(wt)
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("BASE RULE\n")
        with open(os.path.join(wt, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("WORKTREE RULE\n")
        skill = LLMSkill(LLM(), lang="en", workspace=self.tmp)
        self.assertIn("BASE RULE", skill._agents_instructions())
        wt_block = skill._agents_instructions(wt)
        self.assertIn("WORKTREE RULE", wt_block)
        self.assertNotIn("BASE RULE", wt_block)


class AgentsMdStatus(_Base):
    def test_status_lists_global_and_project_agents_md_and_hides_when_disabled(self):
        global_file = os.path.join(self.config_dir, "AGENTS.md")
        with open(global_file, "w", encoding="utf-8") as f:
            f.write("GLOBAL RULE\n")
        with open(os.path.join(self.tmp, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("PROJECT RULE\n")
        agent = Agent(os.path.join(self.tmp, ".goa"), llm="offline", decision="local", lang="en")
        info = agent.status_info()
        self.assertEqual(len(info["agents_md"]), 2)
        self.assertTrue(info["agents_md"][0].endswith("AGENTS.md"))
        self.assertEqual(info["agents_md"][1], "AGENTS.md")

        os.environ["GOA_AGENTS_MD"] = "0"
        self.assertEqual(agent.status_info()["agents_md"], [])

    def test_status_shows_global_agents_md_even_without_project_agents_md(self):
        global_file = os.path.join(self.config_dir, "AGENTS.md")
        with open(global_file, "w", encoding="utf-8") as f:
            f.write("GLOBAL ONLY\n")
        agent = Agent(os.path.join(self.tmp, ".goa"), llm="offline", decision="local", lang="en")
        info = agent.status_info()
        self.assertEqual(len(info["agents_md"]), 1)
        self.assertTrue(info["agents_md"][0].endswith("AGENTS.md"))


if __name__ == "__main__":
    unittest.main()
