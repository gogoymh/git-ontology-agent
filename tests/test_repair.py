"""A conversation whose files were damaged opens again at the newest state that reads, and says so once."""
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

from goa import packfile, repair
from goa.agent import Agent
from goa.gitstore import Repo

ORDER = "견적서: 수량 8개, 단가 25000원"     # 220,000 with VAT
LATER = "수량을 12개로 바꿔줘"               # 330,000


def say(g, *messages):
    return " ".join(a.text for m in messages for a in g.submit(m) + g.run())


def spoil(path, how="empty"):
    os.chmod(path, 0o644)
    with open(path, "rb") as f:
        data = f.read()
    with open(path, "wb") as f:
        f.write({"empty": b"", "half": data[:len(data) // 2], "zero": bytes(len(data))}[how])


class Damaged(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "c")
        self.g = Agent(self.path, lang="ko")
        say(self.g, ORDER, LATER)

    def git(self, *names):
        return os.path.join(self.path, ".git", *names)

    def loose(self, sha):
        return self.git("objects", sha[:2], sha[2:])

    def total(self, g):
        return g.repo.read_state("main").get("invoice.total").value

    def reopened(self):
        with self.assertLogs("goa.repair", "WARNING"):
            return Agent(self.path, lang="ko")

    def test_files_git_reads_first(self):
        for name in ("HEAD", "config"):
            for how in ("empty", "half", "zero"):
                with self.subTest(name=name, how=how):
                    spoil(self.git(name), how)
                    g = self.reopened()
                    self.assertEqual(self.total(g), 330000)
                    self.assertEqual(g.repo.git("rev-parse", "--abbrev-ref", "HEAD"), "main")

    def test_a_branch_file_comes_back_from_its_log(self):
        for name in ("main", "answers", "req/2"):
            with self.subTest(name=name):
                before = self.g.repo.rev(name, fresh=True)
                spoil(self.git("refs", "heads", *name.split("/")), "zero")
                g = self.reopened()
                self.assertEqual(g.repo.rev(name), before)

    def test_a_branch_without_a_log_is_found_by_its_commits(self):
        head = self.g.repo.rev("main")
        os.unlink(self.git("logs", "refs", "heads", "main"))
        spoil(self.git("refs", "heads", "main"))
        self.assertEqual(self.reopened().repo.rev("main"), head)

    def test_the_latest_commit_is_gone(self):
        spoil(self.loose(self.g.repo.rev("main")), "half")
        g = self.reopened()
        self.assertEqual(self.total(g), 220000)
        told = say(g, "안녕")
        self.assertIn("손상되어", told)
        self.assertIn("잃은 요청은 없습니다", told)    # request 2 is still on its branch and is merged again
        self.assertEqual(self.total(g), 330000)
        self.assertNotIn("손상되어", say(g, "안녕"))     # told once

    def test_a_request_that_is_gone_is_named(self):
        repo = self.g.repo
        main, branch = repo.rev("main"), repo.rev("req/2")
        with repo.reading():
            shas = [main, *[sha for sha, _ in repo.log(f"{main}^..req/2")]]
        self.assertGreater(len(shas), 3, branch)
        for sha in shas:
            spoil(self.loose(sha))
        g = self.reopened()
        self.assertEqual(self.total(g), 220000)
        self.assertIn("잃은 요청은 두 번째 요청입니다", say(g, "안녕"))
        say(g, "수량을 9개로 바꿔줘")
        self.assertEqual(self.total(g), 247500)

    def test_a_commit_in_the_middle_is_left_out(self):
        first = self.g.repo.first_parents("main", 9)[1][0]
        spoil(self.loose(first))
        g = self.reopened()
        self.assertEqual(self.total(g), 330000)
        self.assertEqual(len(g.repo.log("answers", n=999)), len(self.g.repo.log("answers", n=999)))
        self.assertEqual(g.repo.git("rev-list", "--count", "main").splitlines()[-1].isdigit(), True)
        again = Agent(self.path, lang="ko")   # sound now: opened without another repair
        self.assertEqual(len(os.listdir(os.path.join(self.path, repair.FOLDER))), 2)
        say(again, "수량을 20개로 바꿔줘")
        self.assertEqual(self.total(again), 550000)

    def test_nothing_is_deleted(self):
        path = self.loose(self.g.repo.rev("main"))
        spoil(path, "half")
        with open(path, "rb") as f:
            left = f.read()
        self.reopened()
        kept = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(self.path, repair.FOLDER)) for f in fs]
        self.assertIn(left, [pathlib.Path(k).read_bytes() for k in kept])

    def packed(self):
        subprocess.run(["git", "-C", self.path, "gc", "-q"], check=True)
        folder = self.git("objects", "pack")
        return os.path.join(folder, next(n for n in os.listdir(folder) if n.endswith(".idx")))

    def test_the_index_of_a_pack_is_made_again(self):
        spoil(self.packed(), "half")
        self.assertEqual(self.total(self.reopened()), 330000)

    def test_a_pack_keeps_what_still_reads(self):
        idx, head = self.packed(), self.g.repo.rev("main", fresh=True)
        pack = packfile._Pack(idx)
        at = pack.find(bytes.fromhex(head))
        pack.close()
        os.chmod(idx[:-4] + ".pack", 0o644)
        with open(idx[:-4] + ".pack", "r+b") as f:   # the latest commit of main, and nothing else
            f.seek(at + 4)
            f.write(bytes(20))
        g = self.reopened()
        self.assertEqual(self.total(g), 220000)
        self.assertIn("잃은 요청은 없습니다", say(g, "안녕"))
        self.assertEqual(self.total(g), 330000)

    def test_packed_refs(self):
        self.packed()
        spoil(self.git("packed-refs"), "half")
        self.assertEqual(self.total(self.reopened()), 330000)

    def test_an_index_that_does_not_read(self):
        with open(self.git("index"), "wb") as f:
            f.write(b"DIRC" + bytes(5))
        self.reopened()
        self.assertFalse(os.path.exists(self.git("index")))

    def test_an_older_file_found_damaged_while_working(self):
        first = self.g.repo.first_parents("main", 9)[1][0]
        tree = self.g.repo._commit_info(first)[0]
        blob = self.g.repo.git("rev-parse", f"{first}:state.yaml")
        self.assertTrue(tree)
        g = Agent(self.path, lang="ko")
        spoil(self.loose(blob))
        for cache in (g.repo._objs, g.repo._states):
            cache.clear()
        with self.assertLogs("goa.repair", "WARNING"):
            told = say(g, "방금 바꾼 거 취소해줘")
        self.assertIn("손상되어", told)
        self.assertIn(self.total(g), (220000, 330000))

    def test_sound_conversations_are_left_alone(self):
        with mock.patch.object(repair, "heal") as heal:
            Agent(self.path, lang="ko")
        heal.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.path, repair.FOLDER)))

    def test_objects_are_on_the_disk_before_a_branch_moves(self):
        order = []
        with mock.patch("goa.gitstore.os.fsync", side_effect=lambda fd: order.append("sync")), \
                mock.patch.object(Repo, "_set_loose", autospec=True, side_effect=lambda *a: order.append("move") or True):
            self.g.repo.commit_state("main", self.g.repo.read_state("req/1"), "x", {})
        self.assertEqual(order, ["sync", "move"])


class NotOurs(unittest.TestCase):
    def test_a_repository_of_the_user_is_never_touched(self):
        with tempfile.TemporaryDirectory() as d:
            run = lambda *a: subprocess.run(["git", "-C", d, "-c", "user.name=u", "-c", "user.email=u@x", *a], check=True, capture_output=True)
            run("init", "-q", "-b", "main")
            with open(os.path.join(d, "a.txt"), "w") as f:
                f.write("mine")
            run("add", "."), run("commit", "-qm", "first")
            sha = Repo(d).rev("main")
            spoil(os.path.join(d, ".git", "objects", sha[:2], sha[2:]))
            before = sorted(os.path.join(a, f) for a, _, fs in os.walk(os.path.join(d, ".git")) for f in fs)
            self.assertFalse(repair.ours(os.path.join(d, ".git")))
            with self.assertLogs("goa.repair", "WARNING"):
                self.assertFalse(repair.mend(Repo(d), "test"))
            self.assertEqual(before, sorted(os.path.join(a, f) for a, _, fs in os.walk(os.path.join(d, ".git")) for f in fs))
            self.assertFalse(os.path.exists(os.path.join(d, repair.FOLDER)))


class OddCharacters(unittest.TestCase):
    def test_each_is_answered_and_nothing_breaks(self):
        with tempfile.TemporaryDirectory() as d:
            g = Agent(os.path.join(d, "c"), lang="ko")
            say(g, ORDER)
            for text in ("\udbff 뭐지", "비고: \udc01", "\x00\x01", "메모\x1b[31m빨강", "\u202e거꾸로"):
                with self.subTest(text=repr(text)):
                    self.assertTrue(say(g, text).strip())
            say(g, LATER)
            self.assertEqual(g.repo.read_state("main").get("invoice.total").value, 330000)
            stored = g.repo.git("log", "--all", "--format=%B")
            self.assertNotIn("\x1b", stored)


if __name__ == "__main__":
    unittest.main()
