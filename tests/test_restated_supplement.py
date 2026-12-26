"""A k1 supplement that says a confirmed claim again with the value it already has changes nothing."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.ontology import CONSTRAINT, DECISION, INVALID, Claim, State
from goa.respond import Responder
from goa.skills import Skill
from tests.test_city_question import KO_SAMPLE, SAMPLE


class QuotaSkill(Skill):
    """`quota` is a given condition; work derives `b` from `quota` and `c` from `b`. A follow-up names
    the claims in `order`: `same` says `quota` again unchanged, `raise` gives it a new value and
    `x` is a new condition nothing depends on."""
    name = "quota"

    def __init__(self, order):
        super().__init__("en")
        self.order = order

    def owns(self, text):
        return True

    def title(self, text):
        return "quota"

    def interpret(self, text, req, state, at):
        if state.get("quota") is None:
            return [Claim("quota", CONSTRAINT, "10", req, label="quota", at=at)]
        said = {"same": Claim("quota", CONSTRAINT, "10", req, label="quota", at=at),
                "raise": Claim("quota", CONSTRAINT, "20", req, label="quota", at=at),
                "x": Claim("note.x", CONSTRAINT, "quiet", req, label="note", at=at)}
        return [said[i] for i in self.order]

    def next_step(self, state, req, at):
        for cid, dep, label in (("b", "quota", "beta"), ("c", "b", "gamma")):
            cur = state.get(cid)
            if cur is None or cur.status == INVALID:
                return [Claim(cid, DECISION, f"{cid} of {state.get(dep).value}", req, label=label,
                              depends_on=[dep], at=at)]
        return None

    def pending(self, state):
        return [label for cid, label in (("b", "beta"), ("c", "gamma"))
                if state.get(cid) is None or state.get(cid).status == INVALID]


_FLOWS = {}                                            # one run per (order, ticks): the tests only read it


class Flow(unittest.TestCase):
    def flow(self, order, ticks=2):
        if (order, ticks) not in _FLOWS:
            _FLOWS[order, ticks] = self._flow(order, ticks)
        return _FLOWS[order, ticks]

    def _flow(self, order, ticks):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang="en", skills=[QuotaSkill(order)])
        agent.submit("start")
        for _ in range(ticks):                         # b = "b of 10", then c = "c of b of 10"
            agent.tick()
        [reply] = agent.submit("the quota again")
        self.assertEqual((reply.kind, reply.relation), ("interim", "k1"))
        branch = agent.repo.read_state("req/1")
        body = agent.repo.log("req/1", n=1)[0][1]
        trailers = dict(line.split(": ", 1) for line in body.splitlines()[1:] if ": " in line)
        final = agent.run()[-1]
        return {"reply": reply.text, "subject": body.splitlines()[0], "trailers": trailers,
                "invalidates": trailers.get("Invalidates", ""),     # an empty trailer is left out
                "final": final.text,
                "branch": {c.id: (c.value, c.status, c.from_) for c in branch},
                "main": {c.id: (c.value, c.status, c.from_) for c in agent.repo.read_state("main")
                         if c.id in ("quota", "b", "c")}}


class RestatedSupplement(Flow):
    """A k1 request that says a condition again with the value it already has."""

    def test_dependents_stay_confirmed(self):
        got = self.flow(("same",))
        self.assertEqual(got["branch"]["b"], ("b of 10", "confirmed", "req.1"))
        self.assertEqual(got["branch"]["c"], ("c of b of 10", "confirmed", "req.1"))
        self.assertEqual(got["invalidates"], "")
        self.assertEqual(got["subject"], "req.2: note")                  # no claim was added

    def test_source_and_final_answer_keep_the_first_request(self):
        got = self.flow(("same",))
        self.assertEqual(got["branch"]["quota"], ("10", "confirmed", "req.1"))
        self.assertEqual(got["main"], {"quota": ("10", "confirmed", "req.1"), "b": ("b of 10", "confirmed", "req.1"),
                                       "c": ("c of b of 10", "confirmed", "req.1")})
        self.assertEqual(got["final"], "Here is the result: b of 10 → c of b of 10.")   # no "second request"
        # the request itself is still on record under its own id
        self.assertEqual(got["branch"]["req.2"], ("the quota again", "confirmed", "req.2"))
        self.assertEqual(got["trailers"]["Request"], "req.2")
        self.assertEqual(got["trailers"]["Relation"], "k1 supplement (confidence 0.94)")

    def test_reply_does_not_say_redoing(self):
        en = self.flow(("same",), ticks=1)["reply"]                      # gamma is still open
        done = self.flow(("same",))["reply"]                             # nothing is open
        self.assertEqual(en, "beta is set: b of 10. The quota is already 10. Still working on the gamma.")
        self.assertEqual(done, "beta is set: b of 10. gamma is set: c of b of 10. The quota is already 10.")
        # the same facts in Korean (the trip test below runs them end to end)
        facts = {"kind": "supplement", "decided": [("KTX", "화 08:00")], "unchanged": [("예산", "50만원")],
                 "working_on": ["숙소", "합계"]}
        ko = Responder(Offline(), "ko").template(facts)
        self.assertEqual(ko, "KTX는 화 08:00로 정했습니다. 예산은 이미 50만원입니다. 지금 숙소, 합계를 진행하는 중입니다.")
        for text in (en, done, ko):
            for word in ("redoing", "Applying", "Noted", "다시 고르는", "반영"):
                self.assertNotIn(word, text)
        # next to a new condition, only the new one is said to be applied
        facts = {"kind": "supplement", "unchanged": [("quota", "10")], "new": [("note", "quiet")],
                 "redoing": ["gamma"]}
        self.assertEqual(Responder(Offline(), "en").template(facts),
                         "The quota is already 10. Applying the note of quiet you mentioned, I'm redoing the gamma.")

    def test_changed_or_new_claim_still_invalidates(self):
        got = self.flow(("raise",))                                      # same id, new value: a real supplement
        self.assertEqual(got["branch"]["quota"], ("20", "confirmed", "req.2"))
        self.assertEqual((got["branch"]["b"][1], got["branch"]["c"][1]), (INVALID, INVALID))
        self.assertEqual(got["invalidates"], "b, c")
        self.assertEqual(got["subject"], "quota: add (20)")
        self.assertEqual(got["reply"], "Applying the quota of 20 you mentioned, I'm redoing the beta and gamma.")
        self.assertEqual(got["main"], {"quota": ("20", "confirmed", "req.2"), "b": ("b of 20", "confirmed", "req.1"),
                                       "c": ("c of b of 20", "confirmed", "req.1")})
        self.assertIn("The quota (20) came from your second request.", got["final"])
        got = self.flow(("same", "x"))                                   # restated next to a new condition
        self.assertEqual(got["branch"]["quota"], ("10", "confirmed", "req.1"))
        self.assertEqual(got["branch"]["note.x"], ("quiet", "confirmed", "req.2"))
        self.assertEqual(got["invalidates"], "")                         # nothing depends on the note
        self.assertEqual(got["subject"], "note.x: add (quiet)")
        self.assertEqual(got["reply"], "beta is set: b of 10. gamma is set: c of b of 10. "
                                       "The quota is already 10. Noted the note of quiet.")
        self.assertIn("The note (quiet) came from your second request.", got["final"])
        self.assertNotIn("quota", got["final"])

    def test_only_a_confirmed_claim_with_the_same_value_is_restated(self):
        said = Claim("quota", CONSTRAINT, "10", "req.2")
        self.assertTrue(State([Claim("quota", CONSTRAINT, "10", "req.1")]).restated(said))
        self.assertFalse(State([Claim("quota", CONSTRAINT, "20", "req.1")]).restated(said))
        self.assertFalse(State().restated(said))
        # an invalid claim said again comes back: it is put, not skipped
        self.assertFalse(State([Claim("quota", CONSTRAINT, "10", "req.1", status=INVALID)]).restated(said))


class TripBudgetSaidAgain(unittest.TestCase):
    """The same case on the trip skill: the budget is said again while the plan is being built."""
    CASES = (
        ("en", "Plan my Busan business trip next week, budget under 500,000 won",
         "Oh, keep the budget under 500,000 won",
         "KTX is set: Tue 08:00 KTX (Seoul→Busan). hotel is set: Hotel A (2 nights, ₩180,000). "
         "The budget is already ₩500,000. Still working on the total.",
         "Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel A (2 nights, ₩180,000) → "
         "total ₩460,000 (within the ₩500,000 budget)."),
        ("ko", "다음 주 부산 출장 일정 짜줘. 예산은 50만원 이하로", "아 예산은 50만원 이하로",
         "KTX는 화 08:00 KTX(서울→부산)로 정했습니다. 숙소는 숙소 A(2박 18만원)로 정했습니다. "
         "예산은 이미 50만원입니다. 지금 합계를 진행하는 중입니다.",
         "일정입니다. 화 08:00 KTX(서울→부산) → 숙소 A(2박 18만원) → 합계 46만원(예산 50만원 안)."))

    def test_plan_survives_the_same_budget(self):
        for lang, first, again, reply, final in self.CASES:
            with self.subTest(lang=lang):
                tmp = tempfile.mkdtemp(prefix="goa-test-")
                self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
                agent = Agent(tmp, lang=lang)
                agent.submit(first)
                for _ in range(3):                                       # KTX, hotel candidates, hotel
                    agent.tick()
                [interim] = agent.submit(again)
                self.assertEqual((interim.kind, interim.relation), ("interim", "k1"))
                state = agent.repo.read_state("req/1")
                for cid in ("constraint.budget", "plan.train", "hotel.candidates", "plan.hotel"):
                    self.assertEqual((state.get(cid).status, state.get(cid).from_), ("confirmed", "req.1"), cid)
                self.assertEqual(interim.text, reply)                    # no "redoing", no "다시 고르는"
                # the final answer credits no part of the plan to the second request
                self.assertEqual(agent.run()[-1].text, final + (KO_SAMPLE if lang == "ko" else SAMPLE))
                self.assertEqual(agent.repo.read_state("main").get("constraint.budget").from_, "req.1")


if __name__ == "__main__":
    unittest.main()
