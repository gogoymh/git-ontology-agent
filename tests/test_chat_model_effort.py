"""`/model` and `/effort` in `goa chat` (PRE-2311): the change reaches the argv of the next LLM call, survives a
restart through the repository's git folder, and an engine with no effort setting says so in one line.
No binary, no network: `goa.oauth.runner` is a fake that records the argv goa would run."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, cli, connect, mock, oauth, tuning

KEYS = [v for _, _, v in connect.API_KEYS]


class ChatCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-tune-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") and k not in KEYS + list(mock.FAKE_KEYS)}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config", "env"),
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex",
                   CODEX_HOME=os.path.join(self.tmp, "codex"))
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.repo = os.path.join(self.tmp, "r")
        self.calls = []

        def run(argv, stdin, timeout, cwd, env):
            self.calls.append(argv)
            if argv[1:2] == ["exec"]:
                with open(argv[argv.index("-o") + 1], "w") as f:
                    f.write("{}")
                return 0, "", ""
            return 0, json.dumps({"is_error": False, "result": "{}", "structured_output": {}}), ""
        p = um.patch.object(oauth, "runner", run)
        p.start()
        self.addCleanup(p.stop)

    def chat(self, llm, *lines):
        """One `goa chat` process (in this one) fed these lines; what it printed."""
        out = io.StringIO()
        with um.patch.object(sys, "stdin", io.StringIO("".join(l + "\n" for l in lines))), \
                um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", False):
            self.assertEqual(cli.main(["chat", "--llm", llm, "--decision", "local", "--repo", self.repo,
                                       "--lang", "en"]), 0)
        return out.getvalue()

    def agent(self, llm):
        """The agent a next run opens on the same repository, with what the chat saved put back."""
        import argparse
        return cli._tuned(Agent(self.repo, llm=llm, decision="local", lang="en"), argparse.Namespace(llm=llm))

    def next_call(self, agent):
        """The argv of the first LLM call the next request makes."""
        self.calls.clear()
        agent.submit("Plan my Busan business trip next week")
        for _ in range(3):
            if self.calls:
                break
            try:
                agent.tick()
            except Exception:
                pass
        self.assertTrue(self.calls, "the request made no LLM call")
        return self.calls[0]


class Model(ChatCase):
    def test_model_lists_the_models_and_marks_the_current_one(self):
        out = self.chat("claude-code", "/model")
        for name in tuning.CLAUDE_MODELS:
            self.assertIn(name, out)
        current = [l for l in out.splitlines() if "current" in l]
        self.assertEqual(len(current), 1)
        self.assertIn("sonnet", current[0])
        self.assertIn("/model", out.splitlines()[1])                       # the banner names the commands

    def test_model_switch_reaches_the_next_requests_argv(self):
        out = self.chat("claude-code", "/model opus")
        self.assertIn("claude-code · opus", out)                           # said back at once
        agent = self.agent("claude-code")
        self.assertEqual(agent.llm.model, "opus")
        argv = self.next_call(agent)
        self.assertEqual(argv[argv.index("--model") + 1], "opus")

    def test_model_switch_in_the_same_session_changes_the_shared_llm(self):
        agent = Agent(self.repo, llm="claude-code", decision="local", lang="en")
        with um.patch.object(sys, "stdout", io.StringIO()):
            self.assertTrue(cli._slash(agent, "/model haiku"))
        argv = self.next_call(agent)
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")

    def test_model_unknown_claude_name_is_refused(self):
        out = self.chat("claude-code", "/model gpt-9")
        self.assertIn("unknown Claude model", out)
        self.assertEqual(self.agent("claude-code").llm.model, "sonnet")

    def test_model_codex_lists_what_codex_lists(self):
        os.makedirs(os.environ["CODEX_HOME"])
        with open(os.path.join(os.environ["CODEX_HOME"], "models_cache.json"), "w") as f:
            json.dump({"models": [{"slug": "gpt-a", "visibility": "list"}, {"slug": "gpt-hidden", "visibility": "hide"}]}, f)
        out = self.chat("codex", "/model", "/model gpt-a")
        self.assertIn("gpt-a", out)
        self.assertNotIn("gpt-hidden", out)
        argv = self.next_call(self.agent("codex"))
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-a")

    def test_model_on_the_command_line_wins_over_the_saved_one(self):
        self.chat("claude-code", "/model opus")
        self.assertEqual(self.agent("claude-code:haiku").llm.model, "haiku")

    def test_model_help_lists_both_commands(self):
        out = self.chat("claude-code", "/help")
        self.assertIn("/model", out)
        self.assertIn("/effort", out)


class Effort(ChatCase):
    def test_effort_switch_reaches_claude_codes_argv_and_survives_a_restart(self):
        self.chat("claude-code", "/effort high")
        saved = json.load(open(tuning.path(Agent(self.repo, llm="offline", decision="local").repo)))
        self.assertEqual(saved["claude-code"]["effort"], "high")
        agent = self.agent("claude-code")                                  # a new run on the same repository
        self.assertEqual(agent.llm.effort, "high")
        argv = self.next_call(agent)
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    def test_effort_switch_reaches_codexs_reasoning_effort(self):
        self.chat("codex", "/effort medium")
        argv = self.next_call(self.agent("codex"))
        self.assertIn('model_reasoning_effort="medium"', argv)
        self.assertNotIn('model_reasoning_effort="low"', argv)

    def test_effort_without_a_level_lists_the_levels(self):
        out = self.chat("claude-code", "/effort")
        for level in ("low", "medium", "high"):
            self.assertIn(level, out)

    def test_effort_unknown_level_is_refused(self):
        out = self.chat("claude-code", "/effort turbo")
        self.assertIn("unknown effort", out)
        self.assertNotIn("--effort", self.agent("claude-code").llm.command("s"))

    def test_effort_on_an_engine_without_it_says_so_in_one_line(self):
        out = self.chat("offline", "/effort high")
        said = [l for l in out.splitlines() if "effort" in l and "/model" not in l]
        self.assertEqual(len(said), 1, out)
        self.assertIn("offline has no effort setting", said[0])

    def test_effort_settings_stay_out_of_the_conversation_history(self):
        self.chat("claude-code", "/effort low")
        agent = Agent(self.repo, llm="offline", decision="local")
        self.assertTrue(tuning.path(agent.repo).startswith(os.path.join(agent.repo.path, ".git")))
        self.assertNotIn("goa-settings", agent.repo.git("ls-tree", "-r", "--name-only", "main"))


class Serve(ChatCase):
    """`/model` and `/effort` typed into the React UI: a `tune` command to `goa serve` (PRE-2325)."""

    def serve(self, llm, *cmds):
        """One `goa serve` (in this process) fed these commands; its events."""
        out = io.StringIO()
        lines = "".join(json.dumps(c) + "\n" for c in cmds)
        with um.patch.object(sys, "stdin", io.StringIO(lines)), um.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["serve", "--llm", llm, "--decision", "local", "--repo", self.repo,
                                       "--lang", "en"]), 0)
        return [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]

    def tunes(self, events):
        return [e for e in events if e["type"] == "tune"]

    def test_tune_without_a_value_reports_the_choices(self):
        [t] = self.tunes(self.serve("claude-code", {"type": "tune", "model": ""}))
        self.assertEqual((t["llm"], t["model"], t["ask"], t["changed"], t["error"]), ("claude-code", "sonnet", "model", "", ""))
        self.assertEqual(t["models"], list(tuning.CLAUDE_MODELS))
        self.assertEqual(t["efforts"], list(tuning.CLAUDE_EFFORTS))

    def test_tune_model_and_effort_reach_the_next_argv_and_the_next_session(self):
        events = self.serve("claude-code", {"type": "tune", "model": "opus"}, {"type": "tune", "effort": "high"})
        m, e = self.tunes(events)
        self.assertEqual((m["changed"], m["model"]), ("model", "opus"))
        self.assertEqual((e["changed"], e["effort"]), ("effort", "high"))
        events = self.serve("claude-code")                                 # the next session starts with them
        ready = [x for x in events if x["type"] == "ready"][0]
        self.assertEqual((ready["model"], ready["effort"]), ("opus", "high"))
        argv = self.next_call(self.agent("claude-code"))
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    def test_tune_in_a_running_serve_changes_the_shared_llm(self):
        from goa import serve as serve_mod
        srv = serve_mod.Server(lambda a, s: Agent(self.repo, llm="claude-code", decision="local", lang="en"),
                               io.StringIO(), io.StringIO())
        srv.handle(json.dumps({"type": "tune", "model": "haiku"}))
        argv = self.next_call(srv.agent)
        self.assertEqual(argv[argv.index("--model") + 1], "haiku")

    def test_tune_invalid_values_are_refused_and_not_saved(self):
        m, e = self.tunes(self.serve("claude-code", {"type": "tune", "model": "gpt-9"}, {"type": "tune", "effort": "turbo"}))
        self.assertIn("unknown Claude model", m["error"])
        self.assertIn("unknown effort", e["error"])
        self.assertEqual((m["changed"], e["changed"], e["model"]), ("", "", "sonnet"))
        self.assertFalse(os.path.exists(tuning.path(Agent(self.repo, llm="offline", decision="local").repo)))

    def test_tune_values_with_extra_words_are_refused_whole(self):
        m, e = self.tunes(self.serve("claude-code", {"type": "tune", "model": "opus extra"},
                                     {"type": "tune", "effort": "high now"}))
        self.assertEqual((m["changed"], e["changed"], e["model"], e["effort"]), ("", "", "sonnet", ""))
        self.assertTrue(m["error"] and e["error"])

    def test_tune_effort_on_an_engine_without_it(self):
        [t] = self.tunes(self.serve("offline", {"type": "tune", "effort": "high"}))
        self.assertIsNone(t["efforts"])
        self.assertIn("offline has no effort setting", t["error"])


if __name__ == "__main__":
    unittest.main()
