"""Offline, a question asked while a plan is in progress that changes none of its values is a request of its own
(k3), not a progress check (k5), a correction (k2) or a reason to ask what was meant. A question about the work
itself still reports it, and a correction still changes the plan."""
import unittest

from goa.agent import RELATIONS
from goa.decision import LocalDecision
from tests.test_city_question import DAEGU, KO_DAEGU, KO_PLAN, KO_TRIP, PLAN, TRIP, Base, cannot

NOW = {"en": "Now working on the KTX, hotel candidates, hotel and total.",
       "ko": "지금 KTX, 숙소 후보, 숙소, 합계를 진행하는 중입니다."}


def relation(text, touches=(), names=("Plan my Busan business trip next week Busan trip plan",)):
    asked = {"relation": {"type": "choice", "instructions": "?", "criteria": dict(RELATIONS)}}
    state = {"new": text, "touches": list(touches), "names": list(names), "in_progress": "R1"}
    got = LocalDecision().decide(state, asked)["relation"]
    return got["choice"], got["confidence"]


class Asked(Base):
    def apart(self, ask, lang="en"):
        trip, plan = (KO_TRIP, KO_PLAN) if lang == "ko" else (TRIP, PLAN)
        agent = self.agent(lang, trip)
        before = self.held(agent, "req/1")
        [ack] = agent.submit(ask)
        self.assertEqual(ack.relation, "k3", ack.text)
        self.assertIsNone(agent.pending)                                  # not asked back what was meant
        self.assertIn(ask, ack.text)
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])
        self.assertEqual(self.held(agent, "req/1"), before)
        out = agent.run()
        interim = next(a for a in out if a.relation == "k3")
        final = out[-1]
        still = "부산 출장 일정은 계속 짜고 있습니다." if lang == "ko" else "Still working on the Busan trip plan."
        self.assertEqual(interim.text, f"{cannot(lang, ask)} {still}")
        self.assertEqual((final.kind, final.text), ("final", plan))
        for text in (ack.text, interim.text, final.text):
            for wrong in ("Noted", "메모", NOW[lang]):
                self.assertNotIn(wrong, text)


class StatusWord(Asked):
    def test_a_status_of_something_else_is_not_a_progress_check(self):
        for lang, ask in (("en", "What is the flight status to Busan?"), ("en", "What is the status of the flight?"),
                          ("en", "what is the flight status to busan"), ("ko", "부산 항공편 진행 상황은 어때?")):
            with self.subTest(ask=ask):
                self.apart(ask, lang)

    def test_cli(self):
        out = self.cli(TRIP, "What is the flight status to Busan?")
        self.assertIn(cannot("en", "What is the flight status to Busan?"), out)
        self.assertNotIn("Now working on", out)


class CorrectionWord(Asked):
    def test_a_question_with_a_correction_word_is_not_noted(self):
        for lang, ask in (("en", "Is Busan not too far, actually?"), ("ko", "부산 말고 대구 날씨는 어때?"),
                          ("en", "Is it actually Busan?")):
            with self.subTest(ask=ask):
                self.apart(ask, lang)


class NoQuestionMark(Asked):
    def test_a_question_word_makes_it_a_question(self):
        for lang, ask in (("en", "how far is busan from seoul"), ("en", "what is the weather in daegu"),
                          ("ko", "부산까지 얼마나 걸려")):
            with self.subTest(ask=ask):
                self.apart(ask, lang)

    def test_dont_is_not_a_question_word(self):
        self.assertEqual(relation("Don't fly, take the train instead")[0], "k2")


class StillProgress(Base):
    def test_a_question_about_the_work_reports_it(self):
        for lang, text in (("en", "How far along are you?"), ("en", "how far along are you"),
                           ("en", "What's the status?"), ("en", "status?"), ("en", "How is the progress?"),
                           ("en", "What's the status of the Busan trip?"), ("en", "Where are you?"),
                           ("en", "How much longer will it take?"), ("en", "Any updates on the hotel?"),
                           ("ko", "어디까지 됐어?"), ("ko", "진행 상황 어때?"), ("ko", "부산 출장 진행 상황은 어때?"),
                           ("ko", "진행 상황 알려줘"), ("ko", "얼마나 됐어?")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual((got.relation, got.text), ("k5", NOW[lang]))
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])


class StillCorrection(Base):
    def test_a_correction_changes_the_city(self):
        for lang, text in (("en", "not Busan, Daegu"), ("en", "How about Daegu?"),
                           ("ko", "부산 말고 대구는 어때?"), ("ko", "부산이 아니라 대구야")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k2", got.text)
                last = agent.run()[-1]
                self.assertTrue(last.text.startswith(KO_DAEGU if lang == "ko" else DAEGU), last.text)


if __name__ == "__main__":
    unittest.main()
