"""A correction (k2) that only adds a condition the plan did not have ("How about 500,000 won instead?") says it
applied it, as a supplement does. One that changes a value too says both, and one that only changes a value
answers as before."""
import unittest

from tests.test_city_question import CAPPED, DAEGU, KO_CAPPED, KO_TRIP, TRIP, Base

NOTED = "Noted the budget of ₩500,000."
KO_NOTED = "말씀하신 예산 50만원 조건을 반영했습니다."
WORK = "the KTX, hotel candidates, hotel and total"


class Added(Base):
    def check(self, lang, trip, noted, plan, texts):
        for text in texts:
            with self.subTest(text=text):
                agent = self.agent(lang, trip)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k2", got.text)
                self.assertTrue(got.text.startswith(noted), got.text)
                self.assertIn("Relation: k2 correction", agent.repo.git("log", "-1", "--format=%B", "req/1"))
                last = agent.run()[-1]
                self.assertEqual(last.text, plan)

    def test_english_reply_says_the_budget(self):
        self.check("en", TRIP, NOTED, CAPPED, ("How about 500,000 won instead?", "Show me under 500,000 won instead",
                                               "Actually, keep it under 500,000 won"))

    def test_korean_reply_says_the_budget(self):
        self.check("ko", KO_TRIP, KO_NOTED, KO_CAPPED, ("예산을 50만원으로 바꿔줘", "50만원으로 바꿔줘"))


class Mixed(Base):
    def test_the_new_city_and_the_added_budget_are_both_said(self):
        agent = self.agent("en", TRIP)
        [got] = agent.submit("Daegu instead, under 500,000 won")
        self.assertEqual((got.relation, got.text), ("k2", f"Changed the trip city to Daegu. {NOTED} Dropping {WORK} "
                                                          "found for Busan and redoing them for Daegu."))
        last = agent.run()[-1]
        self.assertTrue(last.text.startswith(DAEGU[:-1] + " (within the ₩500,000 budget)."), last.text)

    def test_in_korean(self):
        agent = self.agent("ko", KO_TRIP)
        [got] = agent.submit("대구로 바꾸고 예산은 50만원으로 해줘")
        self.assertTrue(got.text.startswith(f"출장지를 대구로 바꿨습니다. {KO_NOTED} 부산 기준으로"), got.text)


class Changed(Base):
    def test_a_budget_already_set_is_said_as_changed(self):
        agent = self.agent("en", TRIP, "Keep it under 500,000 won")
        [got] = agent.submit("How about 600,000 won instead?")
        self.assertEqual((got.relation, got.text),
                         ("k2", f"Changed the budget to ₩600,000. Dropping {WORK} found for ₩500,000 and redoing them "
                                "for ₩600,000."))


class Cli(Base):
    def test_it_prints_the_note_and_the_capped_plan(self):
        out = self.cli(TRIP, "How about 500,000 won instead?")
        self.assertIn(NOTED, out)
        self.assertIn(CAPPED, out)


if __name__ == "__main__":
    unittest.main()
