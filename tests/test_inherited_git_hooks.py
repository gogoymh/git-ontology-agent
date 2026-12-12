"""Git settings a parent shell injects through GIT_CONFIG_COUNT/KEY_n/VALUE_n (Preconquer's agent shells point
core.hooksPath at their own hooks) never reach GOA's own commits: a hook that fails cannot block them and a hook
that appends a trailer cannot mix its line into the Request/Relation/Branch/Base trailers. The tests package itself
runs every git without those settings, so a test costs the same CPU on any machine."""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import tests
from goa import gitstore
from goa.gitstore import Repo
from goa.ontology import State
from tests.gitrepo import git, make_repo

INJECTED = "Injected-By: outside-hook"


def _hook(folder: str, name: str, body: str) -> None:
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)


class InheritedGitHooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-inherited-hooks-", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.hooks = os.path.join(self.tmp, "hooks")
        os.mkdir(self.hooks)
        _hook(self.hooks, "pre-commit", "exit 1")
        _hook(self.hooks, "commit-msg", "exit 1")
        _hook(self.hooks, "prepare-commit-msg", 'printf "\\n%s\\n" "' + INJECTED + '" >> "$1"')
        self.injected = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath",
                         "GIT_CONFIG_VALUE_0": self.hooks}

    def test_tests_package_drops_inherited_git_config(self):
        self.assertIs(tests, __import__("tests"))
        for key in os.environ:
            self.assertFalse(key == "GIT_CONFIG_PARAMETERS" or key.startswith(("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_",
                                                                                 "GIT_CONFIG_VALUE_")), key)
        self.assertEqual(os.environ.get("GIT_CONFIG_NOSYSTEM"), "1")
        self.assertEqual(os.environ.get("GIT_CONFIG_GLOBAL"), os.devnull)

    def test_injected_hooks_do_not_reach_goa_commits(self):
        with mock.patch.dict(os.environ, self.injected):
            # the hooks really do run for a plain git under this environment
            plain = os.path.join(self.tmp, "plain")
            subprocess.run(["git", "init", "-q", plain], check=True)
            blocked = subprocess.run(["git", "-C", plain, "-c", "user.name=a", "-c", "user.email=a@b.invalid",
                                      "commit", "-q", "--allow-empty", "-m", "x"], capture_output=True)
            self.assertNotEqual(blocked.returncode, 0)

            repo = Repo(os.path.join(self.tmp, "goa"))
            repo.ensure_main("")
            sha = repo.commit_state("main", State(), "state", {"Request": "req.1", "Branch": "main"})
            # a commit made by git itself, which runs commit hooks when there are any
            repo.git("commit", "-q", "--allow-empty", "-m", "goa: record\n\nRequest: req.2")
            msg = repo.git("log", "-1", "--format=%B")
            with repo.reading():
                first = repo.message(sha)
        self.assertNotIn(INJECTED, msg)
        self.assertIn("Request: req.2", msg)
        self.assertNotIn(INJECTED, first)
        self.assertIn("Request: req.1", first)

    def test_clean_env_is_built_per_call(self):
        with mock.patch.dict(os.environ, dict(self.injected, GIT_CONFIG_KEY_1="x", GIT_CONFIG_VALUE_1="y",
                                              GIT_CONFIG_PARAMETERS="'core.hooksPath'='/x'")):
            env = gitstore.clean_env()
            kept = gitstore.clean_env(hooks=True)
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "core.hooksPath")
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], os.devnull)
        for k in ("GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1", "GIT_CONFIG_PARAMETERS"):
            self.assertNotIn(k, env)
        self.assertFalse([k for k in kept if k.startswith("GIT_CONFIG_") and k not in
                          ("GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL")])
        self.assertNotIn("GIT_CONFIG_COUNT", gitstore.clean_env(hooks=True))

    def test_worktree_record_commit_keeps_repo_hooks_only(self):
        from goa.worktree import WorktreeManager
        ws = os.path.join(self.tmp, "ws")
        make_repo(ws, {"a.txt": "a\n"})
        own = os.path.join(ws, ".git", "hooks")
        os.makedirs(own, exist_ok=True)
        _hook(own, "prepare-commit-msg", 'printf "\\nRepo-Hook: yes\\n" >> "$1"')
        with mock.patch.dict(os.environ, self.injected):
            mgr = WorktreeManager(os.path.join(self.tmp, "goa"), ws)
            wt = mgr.create(1)
            self.assertIsNotNone(wt)
            with open(os.path.join(wt.workdir, "a.txt"), "w") as f:
                f.write("b\n")
            res = mgr.merge(wt, "edit")
        self.assertEqual(res.status, "clean", res.detail)
        msg = git(ws, "log", "-1", "--format=%B")
        self.assertIn("goa: apply req/1", msg)
        self.assertIn("Repo-Hook: yes", msg)
        self.assertNotIn(INJECTED, msg)


if __name__ == "__main__":
    unittest.main()
