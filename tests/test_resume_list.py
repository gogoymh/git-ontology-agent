"""`/resume`: every conversation `goa serve`/`chat`/`ask` opens is remembered, and `goa resume` lists the ones that
answered, newest first, so the terminal UI can open one again and carry on."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from goa import recent

ROOT = Path(__file__).resolve().parent.parent


class ResumeList(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-resume-list-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {**os.environ, "GOA_ENV_FILE": os.devnull, "GOA_CONFIG": os.path.join(self.tmp, "config"),
                    "GOA_CONVERSATIONS": os.path.join(self.tmp, "conversations.json"), "PYTHONPATH": str(ROOT)}
        self.env.pop("GOA_LLM", None)

    def goa(self, *args, stdin="", env=None):
        return subprocess.run([sys.executable, "-m", "goa", *args], input=stdin, capture_output=True, text=True,
                              env={**self.env, **(env or {})}, cwd=self.tmp, timeout=60)

    def ask(self, name, message, env=None):
        repo = os.path.join(self.tmp, name, ".goa")
        res = self.goa("ask", "--repo", repo, "--llm", "offline", "--decision", "local", message, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        return repo

    def listed(self, *extra):
        res = self.goa("resume", "--json", *extra)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)["conversations"]

    def test_lists_answered_conversations_newest_first_without_the_open_one(self):
        # commit times are in seconds: the first conversation is answered an hour earlier instead of a sleep
        hour_ago = "@%d +0000" % (int(time.time()) - 3600)
        a = self.ask("a", "Plan my Busan business trip next week",
                     env={"GIT_COMMITTER_DATE": hour_ago, "GIT_AUTHOR_DATE": hour_ago})
        b = self.ask("b", "By the way, what time is tomorrow's meeting?")
        os.makedirs(os.path.join(self.tmp, "never"))
        rows = self.listed()
        self.assertEqual([r["repo"] for r in rows], [b, a])
        self.assertEqual(rows[1]["title"], "Plan my Busan business trip next week")
        self.assertEqual(rows[0]["title"], "By the way, what time is tomorrow's meeting?")
        self.assertTrue(all(r["requests"] >= 1 and r["updated"] > 0 for r in rows), rows)
        self.assertEqual([r["repo"] for r in self.listed("--exclude", b)], [a])
        shutil.rmtree(os.path.dirname(a))   # a deleted conversation drops out instead of failing the list
        self.assertEqual([r["repo"] for r in self.listed()], [b])
        text = self.goa("resume").stdout
        self.assertIn("1  By the way, what time is tomorrow's meeting?", text)
        self.assertIn("goa resume <number>", text)

    def test_serve_remembers_its_conversation_and_resume_reopens_it_with_history(self):
        repo = os.path.join(self.tmp, "s", ".goa")
        first = self.goa("serve", "--repo", repo, "--llm", "offline", "--decision", "local",
                         stdin=json.dumps({"type": "submit", "text": "Plan my Busan business trip next week"}) + "\n")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual([r["repo"] for r in self.listed()], [repo])
        # what the UI does on /resume: start serve on the chosen repo; the earlier turns come back from git
        again = self.goa("serve", "--repo", self.listed()[0]["repo"], "--llm", "offline", "--decision", "local",
                         stdin=json.dumps({"type": "submit", "text": "Oh, keep the budget under 500,000 won"}) + "\n")
        events = [json.loads(l) for l in again.stdout.splitlines() if l.strip()]
        history = next(e for e in events if e["type"] == "history")
        self.assertIn({"type": "user", "n": 1, "text": "Plan my Busan business trip next week"}, history["items"])
        self.assertIn({"type": "user", "n": 2, "text": "Oh, keep the budget under 500,000 won"}, events)

    def test_chat_resume_lists_then_carries_on_in_the_chosen_conversation(self):
        older = self.ask("a", "Plan my Busan business trip next week")
        lines = ["/resume", "/resume 7", "/resume 1", "What time is tomorrow's meeting?"]
        res = self.goa("chat", "--repo", os.path.join(self.tmp, "now", ".goa"), "--llm", "offline", "--decision",
                       "local", "--lang", "en", stdin="\n".join(lines) + "\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        out = res.stdout
        self.assertIn("1  Plan my Busan business trip next week", out)
        self.assertIn("no conversation 7", out)
        self.assertIn("resumed: Plan my Busan business trip next week", out)
        self.assertGreater(out.index("Here is your plan"), out.index("resumed:"), "the earlier answer is shown again")
        deadline = time.time() + 20   # the chat ends at end of input; the new request lands in the resumed repo
        while time.time() < deadline and "req/2" not in self.goa("log", "--repo", older).stdout:
            time.sleep(0.2)
        self.assertIn("req/2", self.goa("log", "--repo", older).stdout)

    def test_resume_number_out_of_range_or_unknown_folder_fails(self):
        self.ask("a", "Plan my Busan business trip next week")
        res = self.goa("resume", "3")
        self.assertEqual(res.returncode, 1)
        self.assertIn("no conversation 3", res.stderr)
        res = self.goa("resume", os.path.join(self.tmp, "nowhere"))
        self.assertEqual(res.returncode, 1)
        self.assertIn("no conversation repository", res.stderr)

    def test_remember_keeps_one_row_per_folder_and_survives_a_broken_list(self):
        old = os.environ.get("GOA_CONVERSATIONS")
        os.environ["GOA_CONVERSATIONS"] = os.path.join(self.tmp, "list.json")
        self.addCleanup(lambda: os.environ.__setitem__("GOA_CONVERSATIONS", old) if old else None)
        with open(recent.path(), "w") as f:
            f.write("{not json")
        recent.remember(os.path.join(self.tmp, "x"))
        recent.remember(os.path.join(self.tmp, "x"))
        with open(recent.path()) as f:
            self.assertEqual(list(json.load(f)), [os.path.join(self.tmp, "x")])


class TheUsersOwnList(unittest.TestCase):
    def test_a_conversation_in_the_temporary_folder_is_not_put_on_it(self):
        """Checks strip GOA_* and run `goa ask` in the temp folder; 200 of those once pushed every real conversation off the list."""
        with tempfile.TemporaryDirectory(prefix="goa-own-list-") as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") and k != "XDG_CONFIG_HOME"}
            with mock.patch.dict(os.environ, {**env, "HOME": home, "USERPROFILE": home}, clear=True):
                recent.remember(os.path.join(tempfile.gettempdir(), "goa-check", "c"))
                self.assertFalse(os.path.exists(recent.path()))
                recent.remember(os.path.join(os.path.dirname(os.path.realpath(tempfile.gettempdir())), "work", "c"))
                self.assertTrue(recent.path().startswith(home))
                self.assertEqual(len(recent._load()), 1)


if __name__ == "__main__":
    unittest.main()
