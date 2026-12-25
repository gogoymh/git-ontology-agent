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
    # a reply of the right form that did nothing: "{}" is asked for again now (GOA-36)
    NOTHING = '{"claims": [], "done": false, "remaining": []}'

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
                    f.write(self.NOTHING)
                return 0, "", ""
            return 0, json.dumps({"is_error": False, "result": self.NOTHING, "structured_output": json.loads(self.NOTHING)}), ""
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


class PlanningDefaults(ChatCase):
    def test_claude_launch(self):
        argv = self.next_call(self.agent("claude-code"))
        self.assertEqual(argv[argv.index("--model") + 1], "fable")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")

    def test_codex_launch(self):
        os.makedirs(os.environ["CODEX_HOME"])
        rows = [("older", "list", 8, "high"), ("hidden", "hide", 0, "high"),
                ("small", "list", 1, "medium"), ("future", "list", 2, "high")]
        with open(os.path.join(os.environ["CODEX_HOME"], "models_cache.json"), "w") as f:
            json.dump({"models": [{"slug": name, "visibility": visibility, "priority": rank,
                                   "supported_reasoning_levels": [{"effort": level}]}
                                  for name, visibility, rank, level in rows]}, f)
        argv = self.next_call(self.agent("codex"))
        self.assertEqual(argv[argv.index("-m") + 1], "future")
        self.assertIn('model_reasoning_effort="high"', argv)


class Model(ChatCase):
    def test_model_lists_the_models_and_marks_the_current_one(self):
        out = self.chat("claude-code", "/model")
        for name in tuning.CLAUDE_MODELS:
            self.assertIn(name, out)
        current = [l for l in out.splitlines() if "current" in l]
        self.assertEqual(len(current), 1)
        self.assertIn("fable", current[0])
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
        self.assertEqual(self.agent("claude-code").llm.model, "fable")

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
        self.assertIn("high", self.agent("claude-code").llm.command("s"))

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
        self.assertEqual((t["llm"], t["model"], t["ask"], t["changed"], t["error"]), ("claude-code", "fable", "model", "", ""))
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
        self.assertEqual((m["changed"], e["changed"], e["model"]), ("", "", "fable"))
        self.assertFalse(os.path.exists(tuning.path(Agent(self.repo, llm="offline", decision="local").repo)))

    def test_tune_values_with_extra_words_are_refused_whole(self):
        m, e = self.tunes(self.serve("claude-code", {"type": "tune", "model": "opus extra"},
                                     {"type": "tune", "effort": "high now"}))
        self.assertEqual((m["changed"], e["changed"], e["model"], e["effort"]), ("", "", "fable", "high"))
        self.assertTrue(m["error"] and e["error"])

    def test_tune_effort_on_an_engine_without_it(self):
        [t] = self.tunes(self.serve("offline", {"type": "tune", "effort": "high"}))
        self.assertIsNone(t["efforts"])
        self.assertIn("offline has no effort setting", t["error"])


class CrossSessionPersistence(ChatCase):
    """PRE-3120: model and effort set via /model and /effort persist across brand-new sessions (different `.goa` repos)."""

    def serve_in(self, repo, llm, *cmds):
        out = io.StringIO()
        lines = "".join(json.dumps(c) + "\n" for c in cmds)
        with um.patch.object(sys, "stdin", io.StringIO(lines)), um.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["serve", "--llm", llm, "--decision", "local", "--repo", repo,
                                       "--lang", "en"]), 0)
        return [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]

    def chat_in(self, repo, llm, *lines):
        out = io.StringIO()
        with um.patch.object(sys, "stdin", io.StringIO("".join(l + "\n" for l in lines))), \
                um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", False):
            self.assertEqual(cli.main(["chat", "--llm", llm, "--decision", "local", "--repo", repo,
                                       "--lang", "en"]), 0)
        return out.getvalue()

    def test_serve_model_and_effort_persist_into_new_session_repo(self):
        repo1 = os.path.join(self.tmp, "session-1", "goa", ".goa")
        repo2 = os.path.join(self.tmp, "session-2", "goa", ".goa")
        repo3 = os.path.join(self.tmp, "session-3", "goa", ".goa")

        self.serve_in(repo1, "claude-code", {"type": "tune", "model": "opus"}, {"type": "tune", "effort": "high"})
        self.assertTrue(os.path.isfile(tuning.global_path()))

        # Brand-new session folder (no per-repo goa-settings.json): starts on opus + high.
        events = self.serve_in(repo2, "claude-code")
        ready = [e for e in events if e["type"] == "ready"][0]
        self.assertEqual((ready["model"], ready["effort"]), ("opus", "high"))

        # Updating model and effort in session 2 updates subsequent new sessions AND reopening session 1.
        self.serve_in(repo2, "claude-code", {"type": "tune", "model": "haiku"}, {"type": "tune", "effort": "max"})
        ready3 = [e for e in self.serve_in(repo3, "claude-code") if e["type"] == "ready"][0]
        self.assertEqual((ready3["model"], ready3["effort"]), ("haiku", "max"))
        ready1 = [e for e in self.serve_in(repo1, "claude-code") if e["type"] == "ready"][0]
        self.assertEqual((ready1["model"], ready1["effort"]), ("haiku", "max"))

    def test_chat_ask_and_mcp_all_restore_saved_model_and_effort_in_fresh_repo(self):
        repo1 = os.path.join(self.tmp, "s1")
        repo2 = os.path.join(self.tmp, "s2")
        repo3 = os.path.join(self.tmp, "s3")

        self.chat_in(repo1, "claude-code", "/model opus", "/effort xhigh")

        # Fresh `goa chat` banner shows restored model and effort.
        out = self.chat_in(repo2, "claude-code")
        self.assertIn("claude-code · opus · effort xhigh", out)

        # Fresh `goa ask --json` ready event carries restored model and effort.
        ask_out = io.StringIO()
        with um.patch.object(sys, "stdout", ask_out), um.patch.object(cli, "_TTY", False):
            # Capture ready event via --json with offline-like local decision; fake oauth runner answers LLM calls.
            code = cli.main(["ask", "--json", "--llm", "claude-code", "--decision", "local",
                             "--repo", repo3, "--lang", "en", "Plan my Busan business trip next week"])
        self.assertEqual(code, 0)
        ask_events = [json.loads(l) for l in ask_out.getvalue().splitlines() if l.strip()]
        ask_ready = [e for e in ask_events if e["type"] == "ready"][0]
        self.assertEqual((ask_ready["model"], ask_ready["effort"]), ("opus", "xhigh"))
        self.assertTrue(self.calls)
        self.assertEqual(self.calls[0][self.calls[0].index("--model") + 1], "opus")
        self.assertEqual(self.calls[0][self.calls[0].index("--effort") + 1], "xhigh")

        # `goa mcp` also tunes its created agent from global settings.
        import argparse
        from goa import mcp as mcp_mod
        created = []
        def fake_serve_mcp(factory, inp, outp):
            created.append(factory())
            return 0
        with um.patch.object(mcp_mod, "serve_mcp", fake_serve_mcp):
            self.assertEqual(cli.cmd_mcp(argparse.Namespace(
                cmd="mcp", llm="claude-code", decision="local", lang="en",
                repo=os.path.join(self.tmp, "s4"), mock=False)), 0)
        self.assertEqual((created[0].llm.model, created[0].llm.effort), ("opus", "xhigh"))

    def test_providers_keep_independent_global_settings(self):
        repo1 = os.path.join(self.tmp, "p1")
        repo2 = os.path.join(self.tmp, "p2")
        self.serve_in(repo1, "claude-code", {"type": "tune", "model": "opus"}, {"type": "tune", "effort": "high"})
        self.serve_in(repo1, "codex", {"type": "tune", "model": "gpt-5.4"}, {"type": "tune", "effort": "xhigh"})

        c_ready = [e for e in self.serve_in(repo2, "claude-code") if e["type"] == "ready"][0]
        x_ready = [e for e in self.serve_in(repo2, "codex") if e["type"] == "ready"][0]
        self.assertEqual((c_ready["model"], c_ready["effort"]), ("opus", "high"))
        self.assertEqual((x_ready["model"], x_ready["effort"]), ("gpt-5.4", "xhigh"))

    def test_legacy_repo_only_settings_still_restore_without_global_file(self):
        legacy_repo = os.path.join(self.tmp, "legacy")
        agent = Agent(legacy_repo, llm="offline", decision="local", lang="en")
        with open(tuning.path(agent.repo), "w", encoding="utf-8") as f:
            json.dump({"claude-code": {"model": "haiku", "effort": "medium"}}, f)
        self.assertFalse(os.path.exists(tuning.global_path()))
        ready = [e for e in self.serve_in(legacy_repo, "claude-code") if e["type"] == "ready"][0]
        self.assertEqual((ready["model"], ready["effort"]), ("haiku", "medium"))

    def test_explicit_cli_and_env_overrides_win_over_saved_settings(self):
        repo1 = os.path.join(self.tmp, "e1")
        repo2 = os.path.join(self.tmp, "e2")
        self.serve_in(repo1, "claude-code", {"type": "tune", "model": "opus"}, {"type": "tune", "effort": "high"})

        # Explicit CLI `--llm claude-code:haiku` overrides model while keeping saved effort.
        ready_cli = [e for e in self.serve_in(repo2, "claude-code:haiku") if e["type"] == "ready"][0]
        self.assertEqual((ready_cli["model"], ready_cli["effort"]), ("haiku", "high"))

        # Generic GOA_MODEL / GOA_EFFORT env vars (used by Preconquer project defaults) win over saved settings.
        with um.patch.dict(os.environ, {"GOA_MODEL": "sonnet", "GOA_EFFORT": "low"}):
            ready_env = [e for e in self.serve_in(repo2, "claude-code") if e["type"] == "ready"][0]
            self.assertEqual((ready_env["model"], ready_env["effort"]), ("sonnet", "low"))

        # GOA_EFFORT=max caps safely to xhigh for Codex.
        with um.patch.dict(os.environ, {"GOA_MODEL": "gpt-5.4", "GOA_EFFORT": "max"}):
            ready_codex = [e for e in self.serve_in(repo2, "codex") if e["type"] == "ready"][0]
            self.assertEqual((ready_codex["model"], ready_codex["effort"]), ("gpt-5.4", "xhigh"))

        # Saved global settings themselves were not overwritten by the temporary env override.
        ready_after = [e for e in self.serve_in(repo2, "claude-code") if e["type"] == "ready"][0]
        self.assertEqual((ready_after["model"], ready_after["effort"]), ("opus", "high"))

    def test_concurrent_sessions_changing_model_and_effort_do_not_clobber_each_other(self):
        a = Agent(os.path.join(self.tmp, "c1"), llm="claude-code", decision="local", lang="en")
        b = Agent(os.path.join(self.tmp, "c2"), llm="claude-code", decision="local", lang="en")
        self.assertEqual(tuning.change(a.repo, a.llm, "model", "opus"), "")
        self.assertEqual(tuning.change(b.repo, b.llm, "effort", "high"), "")
        ready = [e for e in self.serve_in(os.path.join(self.tmp, "c3"), "claude-code") if e["type"] == "ready"][0]
        self.assertEqual((ready["model"], ready["effort"]), ("opus", "high"))


if __name__ == "__main__":
    unittest.main()
