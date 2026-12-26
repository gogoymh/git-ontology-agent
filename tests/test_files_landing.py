"""GOA-46: edits go into the user's folder without a merge, a reset or a checkout there, whatever the folder is in the middle of."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from goa import landing
from goa.worktree import WorktreeManager, _secret_line
from tests.gitrepo import git, make_repo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINES = "".join(f"l{i}\n" for i in range(12))


class Folder(unittest.TestCase):
    vcs = True

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="goa-landing-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "ws")
        if self.vcs:
            make_repo(self.ws, {"a.txt": LINES, "b.txt": "bee\n"})
        else:
            os.mkdir(self.ws)
            self.write("a.txt", LINES)
            self.write("b.txt", "bee\n")
        self.m = self.manager()

    def manager(self):
        return WorktreeManager(os.path.join(self.ws, ".goa"), self.ws)

    def write(self, name, text, at=""):
        path = os.path.join(at or self.ws, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text.encode() if isinstance(text, str) else text)

    def read(self, name):
        try:
            with open(os.path.join(self.ws, name), "rb") as f:
                return f.read().decode()
        except FileNotFoundError:
            return None

    def edit(self, n=1, **files):
        """A finished request that wrote `files` ("a" is a.txt; None deletes), not applied yet."""
        wt = self.m.create(n)
        for name, text in files.items():
            if text is None:
                os.unlink(os.path.join(wt.workdir, f"{name}.txt"))
            else:
                self.write(f"{name}.txt", text, wt.workdir)
        return wt


class Applying(Folder):
    def test_one_commit_on_the_branch_and_nothing_left_behind(self):
        head = git(self.ws, "rev-parse", "HEAD")
        got = self.m.merge(self.edit(a=LINES.replace("l3", "GOA"), b=None, new="n\n"), "fix")
        self.assertEqual((got.status, sorted(got.changes)), ("clean", [("A", "new.txt", False), ("D", "b.txt", False), ("M", "a.txt", False)]))
        self.assertEqual(git(self.ws, "rev-parse", "HEAD^"), head)
        self.assertEqual(git(self.ws, "status", "--porcelain"), "")
        self.assertEqual(git(self.ws, "worktree", "list").count("\n"), 0)
        self.assertFalse([x for x in os.listdir(os.path.join(self.ws, ".goa")) if x != ".git" and x != "goa-files.json"])

    def test_no_command_that_touches_the_users_folder(self):
        ran = []
        real = subprocess.run

        def run(argv, *a, **k):
            if argv[0] == "git":
                ran.append(argv)
            return real(argv, *a, **k)
        self.write("b.txt", "draft\n")
        with mock.patch.object(subprocess, "run", run):
            self.m.merge(self.edit(a="x\n"))
            wt = self.edit(2, a="y\n")
            self.write("a.txt", "z\n")
            self.assertEqual(self.m.merge(wt).status, "conflict")
        inside = [a for a in ran if a[a.index("-C") + 1] == self.ws]
        self.assertTrue(inside)
        self.assertFalse([a for a in inside if {"merge", "reset", "checkout", "stash", "clean", "switch", "commit"} & set(a)
                          ], "none of these runs in the user's folder")

    def test_the_users_own_operation_is_left_alone(self):
        for name, op in (("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase")):
            with self.subTest(op=name):
                wt = self.edit(a=f"{name}\n")
                before, mark = (git(self.ws, "rev-parse", "HEAD"), self.read("a.txt")), os.path.join(self.ws, ".git", name)
                os.mkdir(mark) if name.startswith("rebase") else self.write(".git/" + name, before[0] + "\n")
                got = self.m.merge(wt)
                self.assertEqual((got.status, got.why), ("held", op))
                self.assertEqual((git(self.ws, "rev-parse", "HEAD"), self.read("a.txt")), before)
                os.rmdir(mark) if name.startswith("rebase") else os.unlink(mark)
                self.assertEqual(self.m.apply(1).status, "clean")
                self.assertEqual(self.read("a.txt"), f"{name}\n")

    def test_a_hook_sees_the_commit_and_may_format_it(self):
        self.write(".git/hooks/pre-commit", "#!/bin/sh\ngrep -q bad a.txt && { echo 'no bad words' >&2; exit 1; }\necho formatted >> a.txt\ngit add a.txt\n")
        os.chmod(os.path.join(self.ws, ".git/hooks/pre-commit"), 0o755)
        got = self.m.merge(self.edit(a="bad\n"))
        self.assertEqual((got.status, got.why, got.detail, self.read("a.txt")), ("held", "hook", "no bad words", LINES))
        self.assertEqual(self.m.merge(self.edit(2, a="good\n")).status, "clean")
        self.assertEqual((self.read("a.txt"), git(self.ws, "status", "--porcelain")), ("good\nformatted\n", ""))

    def test_the_mode_of_a_file_stays(self):
        os.chmod(os.path.join(self.ws, "a.txt"), 0o600)
        self.m.merge(self.edit(a="x\n"))
        self.assertEqual(os.stat(os.path.join(self.ws, "a.txt")).st_mode & 0o777, 0o600)


class CutOff(Folder):
    def die(self, at):
        """Apply an edit of three files in a process that dies at `at`."""
        wt = self.edit(a="one\n", b=None, c="three\n")
        code = (f"import os,sys; sys.path.insert(0,{ROOT!r})\nfrom goa import landing; from goa.worktree import *\n"
                f"P=landing.Place; real=P._put; n=[0]\ndef put(*a):\n    n[0]+=1\n    if n[0]==2: os._exit(9)\n    real(*a)\n"
                + {"files": "P._put=put\n", "index": "P._fix_index=lambda *a: os._exit(9)\n"}[at]
                + f"m=WorktreeManager({self.m.repo_dir!r},{self.ws!r}); m.merge(Worktree(1,{wt.branch!r},{wt.root!r},{wt.workdir!r},{wt.base!r},'refs/heads/main'))\n")
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 9)

    def done(self):
        return (self.read("a.txt"), self.read("b.txt"), self.read("c.txt"))

    def note(self):
        with open(os.path.join(self.m.repo_dir, "goa-landing.json")) as f:
            return json.load(f)

    def test_finished_when_the_files_were_cut_off(self):
        self.die("files")
        self.manager()
        self.assertEqual((self.done(), git(self.ws, "status", "--porcelain")), (("one\n", None, "three\n"), ""))

    def test_finished_when_the_branch_had_moved_before_all_files_were_written(self):
        self.die("files")
        git(self.ws, "update-ref", "refs/heads/main", self.note()["new"])
        self.manager()
        self.assertEqual((self.done(), git(self.ws, "status", "--porcelain")), (("one\n", None, "three\n"), ""))

    def test_finished_when_only_the_index_was_left(self):
        self.die("index")
        self.manager()
        self.assertEqual((self.done(), git(self.ws, "status", "--porcelain")), (("one\n", None, "three\n"), ""))

    def test_taken_back_when_the_user_went_on(self):
        self.die("files")
        done = [p for p, *_ in self.note()["files"]][0]
        other = next(p for p in ("a.txt", "b.txt") if p != done)
        self.write(other, "typed by the user\n")
        m = self.manager()
        self.assertEqual(self.read(other), "typed by the user\n")
        self.assertEqual(self.read(done), {"a.txt": LINES, "b.txt": "bee\n", "c.txt": None}[done])
        self.assertFalse(os.path.exists(os.path.join(m.repo_dir, "goa-landing.json")))
        root = os.path.join(m.repo_dir, "worktrees", "req-1")
        self.assertEqual(self.m.merge(m.restore(1, root=root)).status, "conflict")   # the edit itself is there still
        self.assertTrue(git(self.ws, "rev-parse", self.m.kept_ref(1)))


if __name__ == "__main__":
    unittest.main()
