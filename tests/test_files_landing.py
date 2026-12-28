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

    def test_another_branch_and_a_dropped_commit(self):
        git(self.ws, "branch", "release")
        self.write("b.txt", "dropped\n")
        git(self.ws, "commit", "-qam", "to drop")
        dropped = git(self.ws, "rev-parse", "HEAD")
        wt = self.edit(a="mine\n")
        git(self.ws, "checkout", "-q", "release")
        got = self.m.merge(wt)
        self.assertEqual((got.why, got.on, got.detail), ("branch", "main", "release"))
        git(self.ws, "checkout", "-q", "main")
        git(self.ws, "reset", "-q", "--hard", "HEAD~1")
        self.assertEqual(self.manager().apply(1).status, "clean")   # the branch is read from the commit, so after a restart too
        self.assertEqual((self.read("a.txt"), self.read("b.txt")), ("mine\n", "bee\n"))
        self.assertNotIn(dropped, git(self.ws, "rev-list", "HEAD"))

    def test_on_no_branch(self):
        git(self.ws, "checkout", "-q", "--detach")
        self.assertEqual(self.m.merge(self.edit(a="x\n")).status, "clean")
        self.assertEqual(git(self.ws, "show", "HEAD:a.txt"), "x")
        self.assertEqual(git(self.ws, "show", "main:b.txt"), "bee")

    def test_uncommitted_edits_are_seen_and_never_committed(self):
        self.write("a.txt", LINES.replace("l1\n", "USER\n"))
        self.write("draft.md", "mine\n")
        git(self.ws, "add", "draft.md")
        before = git(self.ws, "status", "--porcelain")
        wt = self.m.create(1)
        with open(os.path.join(wt.workdir, "a.txt")) as f:
            seen = f.read()
        self.assertIn("USER", seen)
        self.write("a.txt", seen.replace("l9", "GOA"), wt.workdir)
        self.write("b.txt", "GOA\n", wt.workdir)
        got = self.m.merge(wt)
        self.assertEqual(sorted(got.changes), [("M", "a.txt", True), ("M", "b.txt", False)])
        self.assertEqual(self.read("a.txt"), LINES.replace("l1\n", "USER\n").replace("l9", "GOA"))
        self.assertEqual(git(self.ws, "status", "--porcelain"), before)
        self.assertNotIn("USER", git(self.ws, "log", "-p", "HEAD"))

    def test_an_edit_of_the_same_length_in_the_same_second_is_seen(self):
        for i in range(6):   # git tells such a file by the time of its index, which a copy has to keep
            self.assertEqual(self.m.merge(self.edit(i + 1, a=self.read("a.txt").replace(f"l{i}\n", f"G{i}\n"))).status, "clean")
            self.write("a.txt", self.read("a.txt").replace("l10\n" if i % 2 == 0 else "u10\n", "u10\n" if i % 2 == 0 else "l10\n"))
        self.assertEqual(self.read("a.txt").split()[:7], ["G0", "G1", "G2", "G3", "G4", "G5", "l6"])
        self.assertIn("l10\n", self.read("a.txt"))

    def test_a_file_that_changes_while_it_is_applied(self):
        wt, real, times = self.edit(a=LINES.replace("l3", "GOA")), landing.Place._journal, []

        def journal(place, what):
            real(place, what)
            if not times:
                times.append(1)
                self.write("a.txt", LINES.replace("l9", "typed meanwhile"))
        with mock.patch.object(landing.Place, "_journal", journal):
            got = self.m.merge(wt)
        self.assertEqual((got.status, got.changes), ("clean", [("M", "a.txt", True)]))
        self.assertEqual(self.read("a.txt"), LINES.replace("l3", "GOA").replace("l9", "typed meanwhile"))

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


class Keeping(Folder):
    def kept(self):
        return git(self.ws, "for-each-ref", "--format=%(refname)", "refs/goa").split()

    def test_what_is_kept_is_never_swept(self):
        self.m.discard(self.edit(a="kept\n"))
        self.m.merge(self.edit(2, a="applied\n"))
        req, done = self.m.kept_ref(1), self.m.done_ref(2)
        self.assertEqual(sorted(self.kept()), sorted([req, done]))
        shutil.rmtree(self.m.repo_dir)
        with mock.patch.object(landing, "DONE_DAYS", -1), mock.patch("goa.worktree.landing.DONE_DAYS", -1, create=True):
            self.m = self.manager()
            self.m.create(1)
        self.assertEqual(self.kept(), [req])
        self.assertEqual(git(self.ws, "show", req + ":a.txt"), "kept")

    def test_a_branch_of_an_earlier_version_stays(self):
        git(self.ws, "branch", "goa/req/1")
        self.m.merge(self.edit(a="x\n"))
        self.assertIn("goa/req/1", git(self.ws, "branch"))

    def test_an_edit_whose_folder_is_gone_comes_back_from_what_was_kept(self):
        wt = self.edit(a="half\n")
        self.m.discard(wt)
        self.assertFalse(os.path.exists(wt.root))
        again = self.manager().restore(1, base=wt.base)
        with open(os.path.join(again.workdir, "a.txt")) as f:
            self.assertEqual(f.read(), "half\n")
        self.assertEqual(self.m.merge(again).status, "clean")
        self.assertEqual(self.read("a.txt"), "half\n")

    def test_a_work_folder_that_is_gone(self):
        wt = self.edit(a="x\n")
        shutil.rmtree(wt.root)
        self.assertEqual(self.m.merge(wt).status, "lost")
        self.assertEqual(self.read("a.txt"), LINES)


class Ignored(Folder):
    def setUp(self):
        super().setUp()
        self.write(".gitignore", ".env\nnode_modules/\n")
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "-qm", "ignore")
        self.write(".env", "KEY=1\n")
        self.write("node_modules/m/index.js", "m\n")

    def test_copies_and_links(self):
        for clones in (True, False):
            with self.subTest(clones=clones), mock.patch.object(landing, "_clone", landing._clone if clones else lambda *a: False):
                n = 1 if clones else 2
                wt = self.edit(n, a=f"x{n}\n")
                self.assertTrue(os.path.exists(os.path.join(wt.root, "node_modules/m/index.js")))
                self.write(".env", "KEY=2\n", wt.root)
                got = self.m.merge(wt)
                self.assertEqual((got.status, got.files, got.ignored), ("clean", ["a.txt"], [".env"]))
                self.assertEqual((self.read(".env"), self.read("node_modules/m/index.js")), ("KEY=1\n", "m\n"))
                self.assertNotIn("node_modules", git(self.ws, "log", "--all", "--name-only", "--format="))

    def test_goa_stays_out_of_git_status(self):
        self.m.merge(self.edit(a="x\n"))
        os.makedirs(os.path.join(self.ws, ".goa", ".git"), exist_ok=True)
        subprocess.run(["git", "init", "-q", os.path.join(self.ws, ".goa")], check=True)
        self.assertEqual(git(self.ws, "status", "--porcelain", "-uall"), "")
        self.manager()
        with open(os.path.join(self.ws, ".git/info/exclude")) as f:
            self.assertEqual(f.read().count("/.goa/"), 1)

    def test_a_private_file_nobody_ignores_is_in_no_commit(self):
        self.write("prod.pem", "secret\n")
        wt = self.edit(a="x\n")
        self.assertTrue(os.path.exists(os.path.join(wt.root, "prod.pem")))
        self.m.merge(wt)
        self.assertNotIn("secret", git(self.ws, "log", "-p", "--all"))


class Plain(Folder):
    vcs = False

    def test_byte_for_byte_there_and_back(self):
        raw = bytes(range(256))
        self.write("pic.bin", raw)
        self.write("dos.txt", "a\r\nb\r\n")
        self.write(".gitattributes", "* text=auto eol=lf\n")
        got = self.m.merge(self.edit(a="x\n", dos="a\r\nc\r\n", b=None))
        self.assertEqual((got.status, self.read("dos.txt"), self.read("b.txt")), ("clean", "a\r\nc\r\n", None))
        self.write("mine.txt", "user\n")
        self.assertEqual(self.m.turn(1, got.files, True, "goa: undo").status, "clean")
        self.assertEqual((self.read("a.txt"), self.read("dos.txt"), self.read("b.txt"), self.read("mine.txt")), (LINES, "a\r\nb\r\n", "bee\n", "user\n"))
        with open(os.path.join(self.ws, "pic.bin"), "rb") as f:
            self.assertEqual(f.read(), raw)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".git")))

    def test_too_large_a_folder_gets_no_snapshot(self):
        with mock.patch.object(landing, "PLAIN_FILES", 1):
            self.assertTrue(self.m.too_large())
            self.assertIsNone(self.m.create(1))
        self.assertTrue(self.m.say_once("too_large"))
        self.assertFalse(self.manager().say_once("too_large"))


class Keys(unittest.TestCase):
    def test_a_key_and_what_only_looks_like_one(self):
        key = "sk-ant-api03-" + "Ab3dE5gH" * 6
        self.assertEqual(_secret_line(f"x = 1\nTOKEN = '{key}'\n"), 2)
        self.assertEqual(_secret_line("DB_PASSWORD=hunter2hunter2\n"), 1)
        for fine in ("PASSWORD = os.environ.get('PASSWORD')", "API_KEY = your-api-key-here1", "password = load_password2()", "x = 1"):
            self.assertEqual(_secret_line(fine), 0, fine)

    def test_quick_on_long_repeated_text(self):
        for piece in ("a.", "PASSWORD=", "sk-", "https://a:", "파일 ", "적용하기 전에 ", "eyJ", "bearer "):
            began = time.process_time()
            _secret_line(piece * (20000 // len(piece)))
            self.assertLess(time.process_time() - began, 3, piece)


if __name__ == "__main__":
    unittest.main()
