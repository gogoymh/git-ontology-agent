"""Tests for `goa logout`, `oauth.logout`, `connect.clear_default`, and `/logout` in `goa chat`."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, cli, connect, oauth


class TestLogout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-logout-")
        self.config = os.path.join(self.tmp, "config", "env")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=self.config,
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex")
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_normalize_tool(self):
        self.assertEqual(oauth.normalize_tool("claude"), "claude")
        self.assertEqual(oauth.normalize_tool("claude-code"), "claude")
        self.assertEqual(oauth.normalize_tool("  CLAUDE-CODE "), "claude")
        self.assertEqual(oauth.normalize_tool("codex"), "codex")
        with self.assertRaises(ValueError):
            oauth.normalize_tool("openai")

    def test_oauth_logout_invokes_official_cli(self):
        seen = []

        def fake_probe(argv):
            seen.append(argv)
            return 0, "Logged out"

        with um.patch.object(shutil, "which", side_effect=lambda b: f"/bin/{b}"), \
             um.patch.object(oauth, "_probe", side_effect=fake_probe):
            self.assertEqual(oauth.logout("claude"), (0, "Logged out"))
            self.assertEqual(oauth.logout("claude-code"), (0, "Logged out"))
            self.assertEqual(oauth.logout("codex"), (0, "Logged out"))

        self.assertEqual(seen, [
            ["/bin/goa-test-claude", "auth", "logout"],
            ["/bin/goa-test-claude", "auth", "logout"],
            ["/bin/goa-test-codex", "logout"],
        ])

    def test_oauth_logout_missing_binary_and_failure(self):
        with um.patch.object(shutil, "which", return_value=None):
            code, detail = oauth.logout("claude")
            self.assertEqual(code, 1)
            self.assertIn("not installed", detail)

        with um.patch.object(shutil, "which", return_value="/bin/goa-test-codex"), \
             um.patch.object(oauth, "_probe", return_value=(1, "keychain locked")):
            code, detail = oauth.logout("codex")
            self.assertEqual(code, 1)
            self.assertIn("keychain locked", detail)

    def test_clear_default_respects_provider_and_keeps_other_lines(self):
        self.assertFalse(connect.clear_default("claude-code"))
        os.makedirs(os.path.dirname(self.config), exist_ok=True)
        with open(self.config, "w", encoding="utf-8") as f:
            f.write("OTHER_VAR=keep\nGOA_LLM=claude-code:opus\n")
        # Non-matching provider leaves config untouched.
        self.assertFalse(connect.clear_default("codex"))
        self.assertEqual(connect.source("GOA_LLM"), "saved")
        # Matching provider removes GOA_LLM and preserves OTHER_VAR.
        self.assertTrue(connect.clear_default("claude-code"))
        self.assertEqual(connect.source("GOA_LLM"), "auto")
        with open(self.config, encoding="utf-8") as f:
            self.assertEqual(f.read(), "OTHER_VAR=keep\n")

    def test_cli_logout_json_clears_matching_default(self):
        connect.save_default("claude-code")
        out, err = io.StringIO(), io.StringIO()
        with um.patch.object(oauth, "logout", return_value=(0, "Logged out")), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["logout", "claude-code", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data, {
            "ok": True,
            "tool": "claude",
            "provider": "claude-code",
            "detail": "Logged out",
            "cleared_default": True,
        })
        self.assertEqual(connect.source("GOA_LLM"), "auto")

    def test_cli_logout_failure_returns_nonzero_and_keeps_default(self):
        connect.save_default("codex")
        out, err = io.StringIO(), io.StringIO()
        with um.patch.object(oauth, "logout", return_value=(1, "not installed")), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["logout", "codex", "--json"])
        self.assertEqual(rc, 1)
        data = json.loads(out.getvalue())
        self.assertFalse(data["ok"])
        self.assertFalse(data["cleared_default"])
        self.assertIn("not installed", err.getvalue())
        self.assertEqual(connect.source("GOA_LLM"), "saved")

    def test_chat_slash_logout(self):
        repo = os.path.join(self.tmp, "chat-repo")
        agent = Agent(repo, llm="claude-code", decision="local", lang="en")
        connect.save_default("claude-code")
        out = io.StringIO()
        with um.patch.object(oauth, "logout", return_value=(0, "Logged out")) as m_out, \
             contextlib.redirect_stdout(out):
            self.assertTrue(cli._slash(agent, "/logout"))
        m_out.assert_called_once_with("claude")
        self.assertIn("signed out of claude", out.getvalue())
        self.assertEqual(connect.source("GOA_LLM"), "auto")

        # Offline agent without argument explains usage.
        offline_agent = Agent(os.path.join(self.tmp, "off-repo"), llm="offline", decision="local", lang="en")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(cli._slash(offline_agent, "/logout"))
        self.assertIn("not a sign-in provider", out.getvalue())

        # Invalid argument prints usage.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(cli._slash(offline_agent, "/logout bogus"))
        self.assertIn("usage: /logout", out.getvalue())

        # /help lists /logout.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(cli._slash(offline_agent, "/help"))
        self.assertIn("/logout", out.getvalue())


if __name__ == "__main__":
    unittest.main()
