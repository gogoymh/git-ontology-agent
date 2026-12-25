"""Numbers read as they were written, and nothing made up: work that is not there, values never given. Offline and with a
simulated model (`--mock`), where the same must hold."""
import os
import unittest
from unittest import mock as um

from goa import mock
from goa.agent import Agent
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 45000원"


class Numbers(unittest.TestCase):
    def test_mixed_and_spoken(self):
        for said, price in (("단가 2만5천원", 25000), ("단가 만이천원", 12000), ("단가 1만 2천원", 12000), ("단가 3.5만원", 35000)):
            with self.subTest(said=said):
                self.assertEqual(Talk(self, f"견적서: 수량 4개, {said}").values()["invoice.price"], price)


class NeverSaid(unittest.TestCase):
    def test_a_finished_request_nobody_made(self):
        for lang, ask in (("ko", "계약서 다 보냈어?"), ("ko", "지난주 회의록 정리됐어?"), ("en", "Did you email the vendor yet?")):
            with self.subTest(ask=ask):
                talk = Talk(self, lang=lang)
                said = talk.say(ask)
                self.assertNotRegex(said, r"보냈습니다|정리했습니다|I (?:have )?(?:sent|emailed)")
                self.assertFalse([c for c in talk.values() if not c.startswith("fact.")])

    def test_a_change_without_a_value_is_asked_for(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        said = talk.say("단가 좀 바꿔줘")
        self.assertIn("단가", said)
        self.assertEqual(talk.head(), head)
        talk.say("52000원")
        self.assertEqual(talk.values()["invoice.price"], 52000)

    def test_a_fact_comes_back_as_it_was_said(self):
        talk = Talk(self, "창고 위치는 평택이야")
        self.assertIn("평택", talk.say("창고 위치가 어디야?"))
        self.assertNotIn("평택", talk.say("창고 면적이 얼마야?"))

    def test_an_english_question_without_its_mark_is_no_fact(self):
        talk = Talk(self, "how far is incheon from daegu", lang="en")
        self.assertFalse([c for c in talk.values() if c.startswith("fact.")])


class WithAModel(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if k not in mock.FAKE_KEYS and not k.startswith("GOA_")}
        env["GOA_ENV_FILE"] = os.devnull
        for patch in (um.patch.dict(os.environ, env, clear=True), um.patch("urllib.request.urlopen", side_effect=AssertionError("network"))):
            patch.start()
            self.addCleanup(patch.stop)
        session = mock.session()
        session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)

    def talk(self, lang="en"):
        talk = Talk(self, lang=lang)
        talk.agent = Agent(talk.path, llm="anthropic", decision="typesafe", lang=lang)
        self.assertFalse(talk.agent.llm.offline)
        return talk

    def test_a_fact_is_kept_and_nothing_else_is_answered(self):
        talk = self.talk()
        talk.say("The door code is 4417")
        self.assertIn("4417", talk.say("What is the door code?"))
        self.assertEqual({c: v for c, v in talk.values().items()}, {"fact.1": "4417"})

    def test_a_limit_on_what_the_model_worked_out(self):
        talk = self.talk()
        talk.say("Plan a Busan trip, 2 nights")
        self.assertEqual(talk.values()["plan.total"], "total ₩700,000")
        held = {c: v for c, v in talk.values().items()}
        said = talk.say("Keep the total under 650,000")
        self.assertIn("breaks the limit already", said)
        self.assertEqual({c: v for c, v in talk.values().items() if not c.startswith("limit.")}, held)
        self.assertEqual(talk.values()["limit.2"], "plan.total <= 650000")

    def test_a_limit_said_while_the_work_is_open_goes_to_the_model(self):
        talk = self.talk()
        talk.submit("Plan a Busan trip, 2 nights")
        talk.submit("Keep the total under ₩500,000")
        talk.agent.run()
        self.assertFalse([c for c in talk.values() if c.startswith("limit.")])
        self.assertEqual(talk.values()["constraint.budget"], "₩500,000")


if __name__ == "__main__":
    unittest.main()
