"""Adversarial counterexample tests for `goa serve` tune and tuning persistence."""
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


class AdversarialServeTune(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-adv-tune-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") and k not in KEYS + list(mock.FAKE_KEYS)}
        env.update(
            GOA_ENV_FILE=os.devnull,
            GOA_CONFIG=os.path.join(self.tmp, "config", "env"),
            GOA_CLAUDE_BIN="goa-test-claude",
            GOA_CODEX_BIN="goa-test-codex",
            CODEX_HOME=os.path.join(self.tmp, "codex"),
        )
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

    def serve(self, llm, *cmds):
        out = io.StringIO()
        lines = "".join(json.dumps(c) + "\n" for c in cmds)
        with um.patch.object(sys, "stdin", io.StringIO(lines)), um.patch.object(sys, "stdout", out):
            self.assertEqual(
                cli.main(["serve", "--llm", llm, "--decision", "local", "--repo", self.repo, "--lang", "en"]),
                0,
            )
        return [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]

    def test_codex_serve_tune_uses_models_cache_and_efforts(self):
        os.makedirs(os.environ["CODEX_HOME"])
        with open(os.path.join(os.environ["CODEX_HOME"], "models_cache.json"), "w") as f:
            json.dump(
                {
                    "models": [
                        {
                            "slug": "gpt-5.4",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}],
                        },
                        {"slug": "gpt-secret", "visibility": "hide"},
                    ]
                },
                f,
            )
        events = self.serve(
            "codex",
            {"type": "tune", "model": ""},
            {"type": "tune", "model": "gpt-5.4"},
            {"type": "tune", "effort": "high"},
        )
        tunes = [e for e in events if e["type"] == "tune"]
        self.assertEqual(tunes[0]["models"], ["gpt-5.4"])
        self.assertEqual(tunes[1]["changed"], "model")
        self.assertEqual(tunes[2]["changed"], "effort")
        self.assertEqual(tunes[2]["efforts"], ["low", "high"])
        next_events = self.serve("codex")
        ready = [e for e in next_events if e["type"] == "ready"][0]
        self.assertEqual((ready["model"], ready["effort"]), ("gpt-5.4", "high"))

    def test_claude_full_model_id_persists_and_appears_in_choices(self):
        events = self.serve("claude-code", {"type": "tune", "model": "claude-opus-4-6"})
        [t] = [e for e in events if e["type"] == "tune"]
        self.assertEqual(t["changed"], "model")
        self.assertEqual(t["model"], "claude-opus-4-6")
        self.assertEqual(t["models"][0], "claude-opus-4-6")
        next_events = self.serve("claude-code")
        ready = [e for e in next_events if e["type"] == "ready"][0]
        self.assertEqual(ready["model"], "claude-opus-4-6")

    def test_whitespace_value_reports_without_mutating_and_space_in_model_is_refused(self):
        events = self.serve(
            "claude-code",
            {"type": "tune", "model": "   "},
            {"type": "tune", "model": "opus extra"},
        )
        tunes = [e for e in events if e["type"] == "tune"]
        self.assertEqual((tunes[0]["changed"], tunes[0]["error"], tunes[0]["model"]), ("", "", "sonnet"))
        self.assertEqual(tunes[1]["changed"], "")
        self.assertIn("not a model name", tunes[1]["error"])


if __name__ == "__main__":
    unittest.main()
