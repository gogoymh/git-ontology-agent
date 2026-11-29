"""A k1 interim answer says "redoing" only for invalidated work; work not started yet is just ongoing."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.respond import Responder

from .test_restated_supplement import QuotaSkill


def supplement(case, first, again, ticks, **kw):
    """Run `first`, `ticks` units of work, then the k1 request `again`: the reply and the facts behind it."""
    tmp = tempfile.mkdtemp(prefix="goa-test-")
    case.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    agent = Agent(tmp, **kw)
    agent.submit(first)
    for _ in range(ticks):
        agent.tick()
    seen, write = [], agent.responder.write
    agent.responder.write = lambda facts: seen.append(facts) or write(facts)
    [reply] = agent.submit(again)
    case.assertEqual((reply.kind, reply.relation), ("interim", "k1"))
    return reply.text, seen[-1]


class TripBudgetSupplement(unittest.TestCase):
    """The budget arrives when only the KTX and the hotel candidates are there."""

    def test_korean_reply(self):
        text, _ = supplement(self, "다음 주 부산 출장 일정 짜줘", "아 예산은 50만원 이하로", 2, lang="ko")
        self.assertEqual(text, "KTX는 화 08:00 KTX(서울→부산)로 정했습니다. "
                               "말씀하신 예산 50만원 조건을 반영해 숙소 후보를 다시 고르는 중입니다. "
                               "지금 숙소, 합계를 진행하는 중입니다.")

    def test_english_reply(self):
        text, _ = supplement(self, "Plan my Busan business trip next week",
                             "Oh, keep the budget under 500,000 won", 2, lang="en")
        self.assertEqual(text, "KTX is set: Tue 08:00 KTX (Seoul→Busan). "
                               "Applying the budget of ₩500,000 you mentioned, I'm redoing the hotel candidates. "
                               "Still working on the hotel and total.")


class SplitFacts(unittest.TestCase):
    def split(self, order, ticks):
        _, facts = supplement(self, "start", "more", ticks, lang="en", skills=[QuotaSkill(order)])
        return facts["redoing"], facts["working_on"]

    def test_invalidated_and_unstarted_work_are_apart(self):
        self.assertEqual(self.split(("raise",), 1), (["beta"], ["gamma"]))

    def test_all_invalidated(self):
        self.assertEqual(self.split(("raise",), 2), (["beta", "gamma"], []))

    def test_nothing_invalidated(self):
        self.assertEqual(self.split(("raise",), 0), ([], ["beta", "gamma"]))      # nothing started yet
        self.assertEqual(self.split(("x",), 1), ([], ["gamma"]))                  # nothing depends on the note


class Wording(unittest.TestCase):
    def say(self, lang, redoing, working_on):
        return Responder(Offline(), lang).template(
            {"kind": "supplement", "new": [("quota", "20")], "redoing": redoing, "working_on": working_on})

    def test_all_invalidated_is_all_redone(self):
        self.assertEqual(self.say("en", ["beta", "gamma"], []),
                         "Applying the quota of 20 you mentioned, I'm redoing the beta and gamma.")
        self.assertEqual(self.say("ko", ["beta", "gamma"], []),
                         "말씀하신 quota 20 조건을 반영해 beta, gamma를 다시 고르는 중입니다.")

    def test_nothing_invalidated_is_not_redoing(self):
        en, _ = supplement(self, "start", "more", 0, lang="en", skills=[QuotaSkill(("raise",))])
        self.assertEqual(en, "Noted the quota of 20. Still working on the beta and gamma.")
        self.assertEqual(self.say("ko", [], ["합계"]),
                         "말씀하신 quota 20 조건을 반영했습니다. 지금 합계를 진행하는 중입니다.")


if __name__ == "__main__":
    unittest.main()
