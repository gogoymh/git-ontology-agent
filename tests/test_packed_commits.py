"""Commits read straight from a pack GOA wrote are the ones git reads, and a damaged one is noticed when it is opened."""
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from goa import packfile
from goa.gitstore import Repo


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, text=True).stdout


class PackedCommits(unittest.TestCase):
    def setUp(self):
        keep = tempfile.TemporaryDirectory()
        self.addCleanup(keep.cleanup)
        self.path = os.path.join(keep.name, "c")
        repo = Repo(self.path)
        repo.ensure_main("x: 1\n")
        head = repo.rev("main")
        tree = git(self.path, "rev-parse", "main^{tree}").strip()
        side = repo._commit(tree, [head], "side: 곁가지\n\nRequest: req.2\n")
        long = repo._commit(tree, [head], "long: " + "가나다 " * 2000)      # its size takes three bytes in the pack
        self.shas = [head, side, long, repo._commit(tree, [side, long], "Merge\n\nRequest: req.3")]
        repo._set("main", self.shas[-1], head)
        with mock.patch.object(packfile, "LOOSE_LIMIT", 1):
            self.assertGreater(Repo(self.path).pack_loose(opening=True), 4)

    def test_same_as_git(self):
        repo = Repo(self.path)
        with repo.reading():
            for sha in [self.shas[-1], *self.shas]:
                tree, parents, when, message = repo._commit_info(sha)
                want = git(self.path, "log", "-1", "--format=%T%n%P%n%ct%n%B", sha).split("\n", 3)
                self.assertEqual([tree, " ".join(parents), str(when), message.rstrip()], [*want[:3], want[3].rstrip()])

    def test_a_flipped_byte_is_not_read(self):
        folder = os.path.join(self.path, ".git", "objects", "pack")
        name = os.path.join(folder, next(n for n in os.listdir(folder) if n.endswith(".pack")))
        packs = packfile.Packs(folder, lambda sha: None)
        at = next(off for p in packs._open() for off in [p.find(bytes.fromhex(self.shas[1]))] if off is not None)
        self.assertIsNotNone(packs.commit(bytes.fromhex(self.shas[1])))
        packs.close()
        with open(name, "rb") as f:
            raw = bytearray(f.read())
        for step in (2, 12, 40, 80):
            bad = bytearray(raw)
            bad[at + step] ^= 0x15
            os.chmod(name, 0o644)
            with open(name, "wb") as f:
                f.write(bad)
            packs = packfile.Packs(folder, lambda sha: None)
            packs._open()
            self.assertIsNone(packs.commit(bytes.fromhex(self.shas[1])), step)
            packs.close()


class FewLooseObjects(unittest.TestCase):
    def test_over_the_limit_or_not(self):
        with tempfile.TemporaryDirectory() as top:
            for n in range(300):
                sha = "%02x" % (n % 200) + "%038x" % n
                os.makedirs(os.path.join(top, sha[:2]), exist_ok=True)
                open(os.path.join(top, sha[:2], sha[2:]), "w").close()
            self.assertEqual(packfile.loose_over(top, 300), [])
            self.assertEqual(len(packfile.loose_over(top, 299)), 300)


if __name__ == "__main__":
    unittest.main()
