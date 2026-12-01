"""Reopening tells merged `req/*` branches from open ones by walking main's history once (GOA-96):
the answer matches asking `is_ancestor` branch by branch, in Python and through git alike."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.gitstore import Repo

TRIP = "Plan my Busan business trip next week"
MEETING = "What time is tomorrow's meeting?"
_made = {}


def setUpModule():
    root = tempfile.mkdtemp(prefix="goa-reopen-merged-")
    _made["root"] = root
    path = os.path.join(root, "conv")
    agent = Agent(path, lang="en")
    for text in (TRIP, MEETING, TRIP):  # merged
        agent.submit(text)
        agent.run()
    agent.submit(TRIP)
    agent.tick()
    agent.submit("Stop it")  # cancelled: moved to cancelled/req/<n>
    agent.submit(TRIP)
    agent.tick()
    agent.tick()  # open
    _made["path"] = path


def tearDownModule():
    shutil.rmtree(_made.pop("root"), ignore_errors=True)


def snapshot(agent):
    return json.loads(json.dumps([[[t.branch, t.status, t.requests, t.title] for t in agent.tasks], agent.n,
                                  agent.clock, agent.history()]))


class ReopenMerged(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-reopen-merged-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "conv")
        shutil.copytree(_made["path"], self.path)

    def reqs(self, repo):
        return [b for b in repo.branches("req/") if b.split("/")[-1].isdigit()]

    def test_conversation_mixes_merged_open_and_cancelled(self):
        repo = Repo(self.path)
        merged = repo.merged_into("main", self.reqs(repo))
        self.assertEqual(sorted(merged), ["req/1", "req/2", "req/3"])
        self.assertEqual(sorted(set(self.reqs(repo)) - merged), ["req/6"])
        self.assertTrue(repo.branches("cancelled/req/"))

    def test_matches_is_ancestor_in_python_and_through_git(self):
        repo = Repo(self.path)
        branches = self.reqs(repo) + ["answers"]
        want = {b for b in branches if repo.is_ancestor(b, "main")}
        self.assertEqual(repo.merged_into("main", branches), want)
        with mock.patch.object(Repo, "_resolve", return_value=None):  # Python cannot tell: git answers
            self.assertEqual(repo.merged_into("main", branches), want)
        self.assertEqual(repo.merged_into("main", []), set())

    def test_reopen_same_as_asking_branch_by_branch(self):
        def per_branch(repo, ref, branches):
            return {b for b in branches if repo.is_ancestor(b, ref)}

        with mock.patch.object(Repo, "merged_into", per_branch):
            before = snapshot(Agent(self.path, lang="en"))
        after = snapshot(Agent(self.path, lang="en"))
        self.assertEqual(after, before)
        self.assertEqual([t[0] for t in after[0] if t[1] == "open"], ["req/6"])

    def test_walks_main_once(self):
        calls = []
        real = Repo._ancestors
        with mock.patch.object(Repo, "_ancestors", lambda s, h: calls.append(h) or real(s, h)), \
                mock.patch.object(Repo, "is_ancestor", side_effect=AssertionError("walked per branch")):
            agent = Agent(self.path, lang="en")
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/6"])
        self.assertEqual(calls.count(agent.repo.rev("main")), 1)


if __name__ == "__main__":
    unittest.main()
