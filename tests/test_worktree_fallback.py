"""GOA-21: a host repository that refuses `git worktree add` (here a reference-transaction hook that rejects
every ref update) no longer makes `goa ask` log an ERROR: the request runs in the folder itself after one warning,
and the host keeps no `goa/` branch, worktree or leftover folder."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = """#!/bin/sh
if [ "$1" = prepared ]; then
    echo "refusing every ref update" >&2
    exit 1
fi
exit 0
"""


class RefusedWorktree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-wt-fallback-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"), PYTHONPATH=str(ROOT),
                        NO_COLOR="1", GOA_LOG="info")
        self.host = os.path.join(self.tmp, "host")
        os.makedirs(self.host)
        self.git("init", "-q", "-b", "trunk")
        with open(os.path.join(self.host, "README.md"), "w", encoding="utf-8") as f:
            f.write("user code\n")
        self.git("add", "README.md")
        self.git("-c", "user.name=u", "-c", "user.email=u@example.com", "commit", "-q", "-m", "init")
        hook = os.path.join(self.host, ".git", "hooks", "reference-transaction")
        with open(hook, "w", encoding="utf-8") as f:
            f.write(HOOK)
        os.chmod(hook, os.stat(hook).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.head = self.git("rev-parse", "HEAD").stdout.strip()

    def git(self, *args):
        p = subprocess.run(["git", "-C", self.host, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def ask(self, *messages):
        # --mock --llm claude-code: the simulated sign-in CLI reads the folder, so GOA asks git for a worktree
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--mock", "--llm", "claude-code", "--decision", "local",
                            "--lang", "en", *messages], cwd=self.host, env=self.env, capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout, p.stderr

    def test_ask_answers_in_the_folder_and_leaves_no_branch_or_worktree(self):
        out, err = self.ask("Plan my Busan business trip next week")
        self.assertIn("Agent (final)", out)
        self.assertIn("Here is your plan:", out)
        self.assertNotIn("ERROR", err)
        warned = [l for l in err.splitlines() if "git worktree add refused for req/1" in l]
        self.assertEqual(len(warned), 1, err)
        self.assertIn("WARNING goa.worktree", warned[0])
        # git's own words for the refusal differ by version: 2.50 says "ref updates aborted by hook"
        self.assertRegex(warned[0], r"reference-transaction hook|ref updates aborted by hook")
        branches = self.git("for-each-ref", "--format=%(refname)").stdout.split()
        self.assertEqual(branches, ["refs/heads/trunk"])
        self.assertEqual(len(self.git("worktree", "list", "--porcelain").stdout.split("worktree ")) - 1, 1)
        self.assertFalse(os.path.exists(os.path.join(self.host, ".git", "worktrees")))
        self.assertFalse(os.path.exists(os.path.join(self.host, ".goa", "worktrees")))
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), self.head)

    def test_a_later_request_goes_straight_to_the_folder(self):
        out, err = self.ask("Plan my Busan business trip next week", "What time is tomorrow's meeting?")
        self.assertNotIn("ERROR", err)
        self.assertEqual(err.count("git worktree add refused"), 1, err)  # asked git once, not per request
        self.assertIn("Tomorrow's meeting is at 2:00 PM", out)
        self.assertEqual(out.count("Agent (final)"), 1, out)  # one final answer once both requests are merged
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)").stdout.split(), ["refs/heads/trunk"])


if __name__ == "__main__":
    unittest.main()
