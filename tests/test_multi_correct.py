"""One request that corrects several claims (k2) gives the same result whichever claim comes first."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.ontology import ASSUMPTION, CONSTRAINT, DECISION, INVALID, SUPERSEDED, Claim, State
from goa.respond import Responder
from goa.skills import Skill


class PairSkill(Skill):
    """`a` is given, work derives `b` from `a` and `c` from `b`. A follow-up names the claims in
    `order`: `a` and `b` are corrections, `x` is a new claim, `same` and `same_b` say `a` and `b`
    again unchanged."""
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
                 "b": Claim("b", DECISION, "8", req, label="beta", depends_on=["a"], at=at),
                 "x": Claim("note.x", CONSTRAINT, "quiet", req, label="note", at=at),
                 "same": Claim("a", ASSUMPTION, "1", req, label="alpha", at=at),
                 "same_b": Claim("b", DECISION, "b of 1", req, label="beta", depends_on=["a"], at=at)}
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


_FLOWS = {}                                            # one run per (order, lang): the tests only read it


class Flow(unittest.TestCase):
    def flow(self, order, lang="en"):
        if (order, lang) not in _FLOWS:
            _FLOWS[order, lang] = self._flow(order, lang)
        return _FLOWS[order, lang]

    def _flow(self, order, lang):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang=lang, skills=[PairSkill(order)])
        agent.submit("start")
        agent.tick()
        agent.tick()                                   # b = "b of 1", c = "c of b of 1"
        [reply] = agent.submit("change both")
        self.assertEqual((reply.kind, reply.relation), ("interim", "k2"))
        branch = agent.repo.read_state("req/1")
        body = agent.repo.log("req/1", n=1)[0][1]
        invalidates = next((line.split(":", 1)[1].strip() for line in body.splitlines()
                            if line.startswith("Invalidates:")), "")    # an empty trailer is left out
        final = agent.run()[-1]
        return {"reply": reply.text, "subject": body.splitlines()[0], "invalidates": invalidates,
                "final": final.text, "state": agent.repo.git("show", "req/1:state.yaml"),
                "branch": {c.id: (c.value, c.status) for c in branch},
                "main": {c.id: (c.value, c.status, c.from_) for c in agent.repo.read_state("main")
                         if c.id in ("a", "b", "c")}}


class CorrectTwoClaimsInOneRequest(Flow):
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
        for key in ("invalidates", "main", "final", "subject", "reply", "state"):
            self.assertEqual(first[key], second[key], key)
        self.assertEqual(first["branch"], second["branch"])

    def test_subject_lists_both_corrections(self):
        first, second = self.flow(("a", "b")), self.flow(("b", "a"))
        # each correction under its own id with its own values, not only the first one named
        self.assertEqual(first["subject"], "a: correct (1 → 9); b: correct (b of 1 → 8)")
        self.assertEqual(second["subject"], first["subject"])

    def test_reply_follows_the_invalidated_claim(self):
        # gamma was built on beta, so it is dropped for beta's old value and redone for beta's new one
        for lang, text in (
                ("en", "Changed the alpha to 9. Changed the beta to 8. "
                       "Dropping the gamma found for b of 1 and redoing them for 8."),
                ("ko", "alpha를 9로 바꿨습니다. beta를 8로 바꿨습니다. "
                       "b of 1 기준으로 찾던 gamma는 버리고 8 기준으로 다시 찾고 있습니다.")):
            with self.subTest(lang=lang):
                first, second = self.flow(("a", "b"), lang), self.flow(("b", "a"), lang)
                self.assertEqual(first["reply"], text)
                self.assertEqual(second["reply"], text)


class NewClaimWithCorrection(Flow):
    """A request that adds one claim and corrects another."""

    def test_subject_pairs_each_id_with_its_own_value(self):
        first, second = self.flow(("x", "a")), self.flow(("a", "x"))
        # the correction keeps its own id (never `note.x: correct (1 → 9)`), and the new claim is an add
        self.assertEqual(first["subject"], "a: correct (1 → 9); note.x: add (quiet)")
        self.assertEqual(second["subject"], first["subject"])

    def test_both_orders_agree(self):
        first, second = self.flow(("x", "a")), self.flow(("a", "x"))
        self.assertEqual(first["reply"], "Changed the alpha to 9. Noted the note of quiet. "
                                         "Dropping the beta and gamma found for 1 and redoing them for 9.")
        for key in ("reply", "invalidates", "final", "state", "branch", "main"):
            self.assertEqual(first[key], second[key], key)



class RestatedValue(Flow):
    """A k2 request that says a claim again with the value it already has."""
    KEPT = {"a": ("1", "confirmed", "req.1"), "b": ("b of 1", "confirmed", "req.1"),
            "c": ("c of b of 1", "confirmed", "req.1")}

    def test_dependents_stay_confirmed(self):
        got = self.flow(("same",))
        self.assertEqual(got["branch"]["b"], ("b of 1", "confirmed"))
        self.assertEqual(got["branch"]["c"], ("c of b of 1", "confirmed"))
        self.assertNotIn("a#req.1", got["branch"])
        self.assertEqual(got["invalidates"], "")
        self.assertEqual(got["subject"], "req.2: correct")
        self.assertEqual(got["main"], self.KEPT)

    def test_final_answer_names_no_change(self):
        got = self.flow(("same",))
        self.assertNotIn("changed", got["final"])
        self.assertNotIn("second request", got["final"])
        self.assertEqual(got["main"]["a"], ("1", "confirmed", "req.1"))

    def test_reply_says_nothing_changed(self):
        self.assertEqual(self.flow(("same",))["reply"], "The alpha is already 1.")
        self.assertEqual(self.flow(("same",), "ko")["reply"], "alpha는 이미 1입니다.")
        # work that was still open goes on; it is not said to be redone
        facts = {"kind": "correction", "changed": [], "unchanged": [("alpha", "1")], "working_on": ["gamma"]}
        self.assertEqual(Responder(Offline(), "en").template(facts),
                         "The alpha is already 1. Still working on the gamma.")
        self.assertEqual(Responder(Offline(), "ko").template(facts),
                         "alpha는 이미 1입니다. 지금 gamma를 진행하는 중입니다.")

    def test_only_the_real_correction_invalidates(self):
        got = self.flow(("same", "b"))                 # a restated, b corrected
        self.assertEqual(got["invalidates"], "c")
        self.assertEqual(got["subject"], "b: correct (b of 1 → 8)")
        self.assertEqual(got["main"], {"a": ("1", "confirmed", "req.1"), "b": ("8", "confirmed", "req.2"),
                                       "c": ("c of 8", "confirmed", "req.1")})
        self.assertNotIn("alpha was changed", got["final"])
        got = self.flow(("a", "same_b"))               # a corrected, b (built on a) restated
        self.assertEqual(got["invalidates"], "")       # nothing is reached through the restated claim
        self.assertEqual(got["main"], {"a": ("9", "confirmed", "req.2"), "b": ("b of 1", "confirmed", "req.1"),
                                       "c": ("c of b of 1", "confirmed", "req.1")})
        self.assertEqual(got["reply"], "Changed the alpha to 9. The beta is already b of 1.")

    def test_invalid_claim_said_again_is_restored(self):
        s = State([Claim("a", ASSUMPTION, "1", "req.1", status=INVALID),
                   Claim("b", DECISION, "2", "req.1", depends_on=["a"])])
        _, invalid = s.correct_all([Claim("a", ASSUMPTION, "1", "req.2")])
        self.assertEqual((s.get("a").status, s.get("a").from_, invalid), ("confirmed", "req.2", ["b"]))


class CorrectionSentence(unittest.TestCase):
    """The drop-and-redo sentence is written from `basis`, not from the first changed claim."""
    CITY, NIGHTS = ("city", "Busan", "Daegu"), ("nights", "2 nights", "3 nights")

    def write(self, lang, **facts):
        return Responder(Offline(), lang).template({"kind": "correction", **facts})

    def test_basis_is_not_the_first_change(self):
        facts = {"changed": [self.CITY, self.NIGHTS], "basis": [self.NIGHTS], "dropped": ["hotel"],
                 "redoing": ["hotel"]}
        self.assertEqual(self.write("en", **facts), "Changed the city to Daegu. Changed the nights to 3 nights. "
                         "Dropping the hotel found for 2 nights and redoing them for 3 nights.")
        self.assertEqual(self.write("ko", **facts), "city를 Daegu로 바꿨습니다. nights를 3 nights로 바꿨습니다. "
                         "2 nights 기준으로 찾던 hotel은 버리고 3 nights 기준으로 다시 찾고 있습니다.")

    def test_every_basis_value_is_named(self):
        facts = {"changed": [self.CITY, self.NIGHTS], "basis": [self.CITY, self.NIGHTS], "dropped": ["hotel"],
                 "redoing": ["hotel"]}
        self.assertIn("found for Busan and 2 nights and redoing them for Daegu and 3 nights.",
                      self.write("en", **facts))
        self.assertIn("Busan, 2 nights 기준으로 찾던 hotel은 버리고 Daegu, 3 nights 기준으로", self.write("ko", **facts))

    def test_no_basis_falls_back_to_every_change(self):
        facts = {"changed": [self.CITY], "dropped": [], "redoing": ["hotel"]}
        self.assertEqual(self.write("en", **facts),
                         "Changed the city to Daegu. Dropping the hotel found for Busan and redoing them for Daegu.")

    def test_nothing_changed_still_answers(self):
        for lang, text in (("en", "Redoing the hotel."), ("ko", "hotel을 다시 찾고 있습니다.")):
            self.assertEqual(self.write(lang, changed=[], basis=[], dropped=["hotel"], redoing=["hotel"]), text)
        self.assertEqual(self.write("en", changed=[], basis=[], dropped=[], redoing=[]), "")


class Bases(unittest.TestCase):
    """`State.bases`: the corrected claims a redone claim was built on."""

    def state(self):
        return State([Claim("a", ASSUMPTION, "1", "req.1"), Claim("b", DECISION, "2", "req.1", depends_on=["a"]),
                      Claim("c", DECISION, "3", "req.1", depends_on=["b"]),
                      Claim("d", DECISION, "4", "req.1", depends_on=["a"]),
                      Claim("e", DECISION, "5", "req.1", depends_on=["c", "d"])])

    def test_nearest_corrected_claim_hides_the_ones_above(self):
        s = self.state()
        self.assertEqual(s.bases(["c"], ["a", "b"]), ["b"])                # c hangs on b alone
        self.assertEqual(s.bases(["c"], ["a"]), ["a"])                     # through b, which was not corrected
        self.assertEqual(s.bases(["d"], ["a", "b"]), ["a"])

    def test_several_bases_come_in_state_order(self):
        s = self.state()
        self.assertEqual(s.bases(["e", "c", "d"], ["b", "a"]), ["a", "b"])
        self.assertEqual(s.bases(["d", "c", "e"], ["a", "b"]), ["a", "b"])
        self.assertEqual(s.bases([], ["a"]), [])

    def test_cycle_ends(self):
        s = State([Claim("a", ASSUMPTION, "1", "req.1", depends_on=["b"]),
                   Claim("b", DECISION, "2", "req.1", depends_on=["a"]),
                   Claim("c", DECISION, "3", "req.1", depends_on=["b"])])
        self.assertEqual(s.bases(["c"], ["a"]), ["a"])
        self.assertEqual(s.bases(["c"], ["zzz"]), [])


if __name__ == "__main__":
    unittest.main()
