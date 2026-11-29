"""One request that corrects several claims (k2) gives the same result whichever claim comes first."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.ontology import ASSUMPTION, DECISION, INVALID, SUPERSEDED, Claim
from goa.skills import Skill


class PairSkill(Skill):
    """`a` is given, work derives `b` from `a` and `c` from `b`. A follow-up corrects `a` and `b`
    in one message, and `order` is the order the two corrections reach the agent in."""
    name = "pair"

    def __init__(self, order):
        super().__init__("en")
        self.order = order

    def owns(self, text):
        return True

    def title(self, text):
        return "pair"

    def interpret(self, text, req, state, at):
        if state.get("a") is None:
            return [Claim("a", ASSUMPTION, "1", req, label="alpha", at=at)]
        fixes = {"a": Claim("a", ASSUMPTION, "9", req, label="alpha", at=at),
                 "b": Claim("b", DECISION, "8", req, label="beta", depends_on=["a"], at=at)}
        return [fixes[i] for i in self.order]

    def next_step(self, state, req, at):
        for cid, dep, label in (("b", "a", "beta"), ("c", "b", "gamma")):
            cur = state.get(cid)
            if cur is None or cur.status == INVALID:
                return [Claim(cid, DECISION, f"{cid} of {state.get(dep).value}", req, label=label,
                              depends_on=[dep], at=at)]
        return None

    def pending(self, state):
        return [c.label for c in state if c.status == INVALID]


class CorrectTwoClaimsInOneRequest(unittest.TestCase):
    def flow(self, order):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang="en", skills=[PairSkill(order)])
        agent.submit("start")
        agent.tick()
        agent.tick()                                   # b = "b of 1", c = "c of b of 1"
        [reply] = agent.submit("change both")
        self.assertEqual((reply.kind, reply.relation), ("interim", "k2"))
        branch = agent.repo.read_state("req/1")
        body = agent.repo.log("req/1", n=1)[0][1]
        invalidates = next(line.split(":", 1)[1].strip() for line in body.splitlines()
                           if line.startswith("Invalidates:"))
        final = agent.run()[-1]
        return {"reply": reply.text, "invalidates": invalidates, "final": final.text,
                "branch": {c.id: (c.value, c.status) for c in branch},
                "main": {c.id: (c.value, c.status, c.from_) for c in agent.repo.read_state("main")
                         if c.id in ("a", "b", "c")}}

    def check(self, got):
        # both corrections are the user's word: neither is dropped because of the other
        self.assertEqual(got["branch"]["a"], ("9", "confirmed"))
        self.assertEqual(got["branch"]["b"], ("8", "confirmed"))
        self.assertEqual(got["branch"]["c"][1], INVALID)                  # only the derived claim is redone
        self.assertEqual(got["branch"]["a#req.1"], ("1", SUPERSEDED))
        self.assertEqual(got["branch"]["b#req.1"], ("b of 1", SUPERSEDED))
        self.assertEqual(got["invalidates"], "c")                         # no corrected id, no duplicate
        self.assertIn("Changed the beta to 8.", got["reply"])
        self.assertNotIn("Dropping the beta", got["reply"])               # the new value is never said dropped
        self.assertIn("Dropping the gamma", got["reply"])
        # after the redo the user's value for b is still there, and c is rebuilt on it
        self.assertEqual(got["main"], {"a": ("9", "confirmed", "req.2"), "b": ("8", "confirmed", "req.2"),
                                       "c": ("c of 8", "confirmed", "req.1")})

    def test_parent_first(self):
        self.check(self.flow(("a", "b")))

    def test_child_first(self):
        self.check(self.flow(("b", "a")))

    def test_both_orders_agree(self):
        first, second = self.flow(("a", "b")), self.flow(("b", "a"))
        for key in ("invalidates", "main", "final"):
            self.assertEqual(first[key], second[key], key)
        self.assertEqual(first["branch"], second["branch"])


if __name__ == "__main__":
    unittest.main()
