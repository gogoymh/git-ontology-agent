"""GOA never touches the user's own git repository, and a terminal or a disk never stops it with a traceback.

A shell or a git hook sets GIT_DIR and its like for the user's repository. Each case runs `goa ask` the way a user does, with
such a variable set, and compares every ref and setting of that repository before and after."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from goa import excuse, gitstore
from goa.serve import Events
from goa.worktree import WorktreeManager
from tests.gitrepo import git, make_repo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class UsersRepository(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="goa-users-repo-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.user = os.path.join(self.tmp, "user")
        make_repo(self.user, {"a.txt": "a\n"})
        os.mkdir(os.path.join(self.tmp, "w"))

    def ask(self, *messages, **extra):
        env = {**os.environ, "PYTHONPATH": ROOT, "GOA_ENV_FILE": os.devnull, **extra}
        got = subprocess.run([sys.executable, "-m", "goa", "ask", "--llm", "offline", "--decision", "local", "--lang", "ko", *messages],
                             cwd=os.path.join(self.tmp, "w"), env=env, capture_output=True)
        return got.returncode, (got.stdout + got.stderr).decode("utf-8", "replace")

    def of_user(self):
        return git(self.user, "for-each-ref"), git(self.user, "status", "--short"), git(self.user, "config", "--list", "--local")

    def test_a_shell_or_a_hook_that_points_git_at_it(self):
        gitdir = os.path.join(self.user, ".git")
        git(self.user, "worktree", "add", "-q", os.path.join(self.tmp, "wt"), "-b", "side")
        linked = os.path.join(gitdir, "worktrees", "wt")
        before = self.of_user()
        for extra in ({"GIT_DIR": gitdir}, {"GIT_DIR": gitdir, "GIT_WORK_TREE": self.user}, {"GIT_DIR": linked, "GIT_INDEX_FILE": linked + "/index"},
                      {"GIT_OBJECT_DIRECTORY": gitdir + "/objects", "GIT_QUARANTINE_PATH": gitdir + "/objects"}):
            shutil.rmtree(os.path.join(self.tmp, "w", ".goa"), True)
            code, said = self.ask("견적서: 수량 7개, 단가 4000원", "총액은?", **extra)
            self.assertEqual((code, "30,800" in said), (0, True), (extra, said[-300:]))
            self.assertEqual(self.of_user(), before, extra)

    def test_every_variable_git_names_is_left_out(self):
        named = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True).stdout.split()
        self.assertIn("GIT_DIR", named)
        with mock.patch.dict(os.environ, {k: "x" for k in [*named, "GIT_NAMESPACE"]}):
            for env in (gitstore.clean_env(), gitstore.clean_env(hooks=True)):
                self.assertEqual([k for k in named if k in env and k != "GIT_CONFIG_COUNT"], [])
                self.assertNotIn("GIT_NAMESPACE", env)
            self.assertEqual([k for k in named if k in gitstore.user_env() and not k.startswith("GIT_CONFIG_")], [])

    def test_the_users_folder_is_the_one_worked_on(self):
        other = os.path.join(self.tmp, "other")
        make_repo(other, {"b.txt": "b\n"})
        before = git(other, "for-each-ref")
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(other, ".git")}):
            work = WorktreeManager(os.path.join(self.tmp, "goa"), self.user)
            self.assertEqual(work.toplevel, self.user)
            tree = work.create(1)
            with open(os.path.join(tree.workdir, "a.txt"), "w") as f:
                f.write("changed\n")
            self.assertEqual(work.merge(tree, "edit").status, "clean")
        self.assertEqual(git(other, "for-each-ref"), before)
        with open(os.path.join(self.user, "a.txt")) as f:
            self.assertEqual(f.read(), "changed\n")


class TerminalAndDisk(UsersRepository):
    test_a_shell_or_a_hook_that_points_git_at_it = test_every_variable_git_names_is_left_out = test_the_users_folder_is_the_one_worked_on = None

    def test_an_output_that_cannot_show_korean(self):
        code, said = self.ask("견적서: 수량 7개, 단가 4000원", PYTHONIOENCODING="ascii")
        self.assertEqual((code, "30,800" in said, "Traceback" in said), (0, True, False), said[-300:])

    def test_bytes_that_are_no_text(self):
        self.ask("견적서: 수량 7개, 단가 4000원")
        code, said = self.ask(b"\xfe\x80 " + "수량 9개로".encode())
        self.assertEqual((code, "39,600" in said), (0, True), said[-300:])

    @unittest.skipIf(os.name == "nt" or hasattr(os, "geteuid") and os.geteuid() == 0, "needs a folder this user cannot write")
    def test_a_folder_that_cannot_be_written(self):
        self.ask("견적서: 수량 7개, 단가 4000원")
        folder = os.path.join(self.tmp, "w", ".goa")
        subprocess.run(["chmod", "-R", "a-w", folder])
        self.addCleanup(subprocess.run, ["chmod", "-R", "u+w", folder])
        code, said = self.ask("수량 9개로")
        self.assertNotEqual(code, 0)
        self.assertIn("쓸 수 없습니다", said)
        self.assertIn(folder, said)
        self.assertEqual(len(said.strip().splitlines()), 1, said)

    def test_the_reason_names_the_folder(self):
        self.assertIn("/x/.goa", excuse.why(PermissionError(13, "Permission denied", "/x/.goa"), None, "en"))
        self.assertIn("디스크", excuse.why(OSError(28, "No space left on device", "/x"), None, "ko"))

    def test_json_lines_stay_whole_where_letters_cannot_be_written(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="ascii", errors="replace")
        Events(out).emit("user", text="견적 😀")
        self.assertEqual(json.loads(raw.getvalue())["text"], "견적 😀")


if __name__ == "__main__":
    unittest.main()
