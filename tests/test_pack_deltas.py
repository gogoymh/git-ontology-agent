"""Older versions of a file are packed as deltas: smaller, read the same by git and by Python, and safe to interrupt."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from goa import packfile
from goa.agent import Agent
from goa.gitstore import Repo
from tests.test_pack_write import Case, delta_kinds, every_object, git, indexes, loose, packs


def version(i):
    """Version `i` of a text that grows by a line and changes one."""
    return ("count: %d\n" % i + "".join("line %d of a text that stays as it was written\n" % k for k in range(60 + i))).encode()


class Deltas(Case):
    def grown(self, n, start=0):
        """A repository whose main has `n` versions of state.yaml."""
        path = os.path.join(self.dir, "grown")
        repo = Repo(path)
        for i in range(start, start + n):
            blob = repo._write_object("blob", version(i))
            repo._write_object("tree", b"100644 state.yaml\0" + bytes.fromhex(blob))
            os.utime(os.path.join(path, ".git", "objects", blob[:2], blob[2:]), (1000 + i, 1000 + i))
        return path, os.path.join(path, ".git")

    def test_git_and_python_read_every_version(self):
        path, gitdir = self.grown(80)
        before = every_object(path)
        plain = sum(os.path.getsize(os.path.join(path, ".git", "objects", s[:2], s[2:])) for s in loose(path))
        packfile.pack_loose(gitdir, 0)
        (idx,) = indexes(path)
        self.assertLess(os.path.getsize(idx[:-4] + ".pack") * 1.4, plain)
        self.assertEqual(every_object(path), before)
        git(path, "fsck", "--strict", "--full")
        repo = Repo(path)
        with repo.reading():
            self.assertEqual({sha: repo._object(sha) for sha in before}, before)
        rows = [r.split() for r in git(path, "verify-pack", "-v", idx).decode().splitlines()]
        depths = [int(r[5]) for r in rows if len(r) == 7 and len(r[0]) == 40]
        self.assertGreater(len(depths), 60)
        self.assertEqual(max(depths), packfile._CHAIN)

    def test_the_newest_version_is_whole(self):
        path, gitdir = self.grown(10)
        packfile.pack_loose(gitdir, 0)
        newest = git(path, "hash-object", "--stdin", input=version(9)).decode().strip()
        pack = packfile._Pack(indexes(path)[0])
        self.addCleanup(pack.close)
        self.assertEqual(pack.entry(pack.find(bytes.fromhex(newest)))[0], 3)

    def test_a_pack_with_deltas_folds_into_the_next(self):
        path, gitdir = self.grown(20)
        packfile.pack_loose(gitdir, 0)
        self.grown(20, 20)
        before = every_object(path)
        packfile.pack_loose(gitdir, 0)
        self.assertEqual(packs(path), [80])
        self.assertIn(7, delta_kinds(path)[0])
        self.assertEqual(every_object(path), before)
        git(path, "fsck", "--strict", "--full")

    def test_a_delta_that_does_not_read_back_keeps_the_loose_files(self):
        path, gitdir = self.grown(10)
        kept = loose(path)
        with mock.patch.object(packfile, "make_delta", lambda base, data: packfile._varint(len(base)) + packfile._varint(3) + b"\x03abc"):
            with self.assertRaises(packfile.PackError):
                packfile.pack_loose(gitdir, 0)
        self.assertEqual((loose(path), packs(path)), (kept, []))

    def test_delta_edges(self):
        big = b"".join(b"%d is a line\n" % i for i in range(9000))    # copies longer than 64 KiB
        for base, data in ((b"", b"x"), (b"x\n", b""), (big, big[:-5]), (big, b"new\n" + big), (b"a" * 300, b"a" * 299 + b"b"), (big, big[70000:] + big[:70000])):
            with self.subTest(sizes=(len(base), len(data))):
                self.assertEqual(packfile.apply_delta(base, packfile.make_delta(base, data)), data)


@unittest.skipUnless(hasattr(os, "pread"), "a pack is mapped there")
class Pieces(unittest.TestCase):
    def test_a_file_in_pieces_reads_like_its_bytes(self):
        data = bytes(range(256)) * 90
        with tempfile.TemporaryFile() as f:
            f.write(data)
            f.flush()
            got = packfile._Pieces(f.fileno())
        self.addCleanup(got.close)
        self.assertEqual(len(got), 23040)
        for a, b in ((0, 4), (8190, 8200), (3, 3), (100, 20000), (23030, 23040), (23030, 99999), (23040, 23050), (5, 9)):
            self.assertEqual(got[a:b], data[a:b], (a, b))
        self.assertEqual((got[0], got[257], got[23039]), (0, 1, 255))
        with self.assertRaises(IndexError):
            got[23040]


class Killed(Case):
    """The process dies in the middle of packing: the conversation opens with every object."""

    CODE = """
import os, sys
from goa import packfile
real = getattr(packfile, sys.argv[2])
def dies(*args):
    if sys.argv[3] == "after":
        real(*args)
    os._exit(9)
setattr(packfile, sys.argv[2], dies)
packfile.pack_loose(os.path.join(sys.argv[1], ".git"), 0)
"""

    def test_conversation_opens(self):
        for step, when in (("write_pack", "before"), ("write_pack", "after"), ("_check", "after")):
            with self.subTest(step=step, when=when):
                path = self.long()
                before, copy = every_object(path), path + "-read"
                shutil.copytree(path, copy)    # opening it packs it
                history = Agent(copy, lang="ko").history()
                died = subprocess.run([sys.executable, "-c", self.CODE, path, step, when], cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                self.assertEqual(died.returncode, 9)
                self.assertEqual(Agent(path, lang="ko").history(), history)
                self.assertEqual({k: v for k, v in every_object(path).items() if k in before}, before)
                git(path, "fsck", "--strict", "--full")
                shutil.rmtree(path)
                shutil.rmtree(copy)


def setUpModule():
    from tests import test_pack_write
    test_pack_write.setUpModule()


def tearDownModule():
    from tests import test_pack_write
    test_pack_write.tearDownModule()


if __name__ == "__main__":
    unittest.main()
