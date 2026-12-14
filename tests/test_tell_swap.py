"""Offline, a request to be told something that marks a city or a budget as the one to use instead ("show me Daegu
instead", "대구로 알려줘") and says nothing else sets it on the plan in progress. One that says anything more, or
marks nothing ("tell me about Daegu", "대구 날씨 알려줘"), stays a request of its own (k3)."""
import unittest

from goa.ontology import State
from goa.skills import TripSkill
from tests.test_city_question import DAEGU, KO_CAPPED, KO_DAEGU, KO_TRIP, TRIP, Base, cannot
from tests.test_open_question import Asked

SWAPS = (("en", "Show me Daegu instead"), ("ko", "대구로 알려줘"), ("ko", "부산 말고 대구로 알려줘"),
         ("ko", "부산 말고 대구 알려줘"), ("en", "Show me Daegu, not Busan"), ("en", "Can you show me Daegu instead?"),
         ("en", "Let me know for Daegu instead"), ("ko", "대구로 다시 알려줘"), ("ko", "대구 출장으로 알려줘"),
         ("ko", "대구로 보여줄래?"))


class Swapped(Base):
    def test_the_city_is_changed_in_the_open_request(self):
        for lang, text in SWAPS:
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k2", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                last = agent.run()[-1]
                self.assertTrue(last.text.startswith(KO_DAEGU if lang == "ko" else DAEGU), last.text)


class StillApart(Asked):
    def test_anything_more_or_no_mark_is_a_request_of_its_own(self):
        for lang, ask in (("en", "Tell me about Daegu"), ("ko", "대구 날씨 알려줘"), ("ko", "대구로 가는 방법 알려줘"),
                          ("en", "Tell me about Daegu instead"), ("en", "Show me the weather in Daegu instead"),
                          ("en", "Show me Daegu"), ("ko", "대구 알려줘")):
            with self.subTest(ask=ask):
                self.apart(ask, lang)
                self.assertEqual(TripSkill(lang).interpret(ask, "probe", State(), 0), [])


class Budget(Base):
    def test_it_is_kept_as_a_condition(self):
        for lang, text in (("ko", "50만원으로 알려줘"), ("ko", "50만원 이하로 알려줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k1", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                last = agent.run()[-1]
                self.assertEqual(last.text, KO_CAPPED)


class Cli(Base):
    def test_it_prints_the_new_plan(self):
        for lang, trip, swap, plan in (("en", TRIP, "Show me Daegu instead", DAEGU),
                                       ("ko", KO_TRIP, "대구로 알려줘", KO_DAEGU)):
            with self.subTest(swap=swap):
                out = self.cli(trip, swap, lang=lang)
                self.assertIn(plan, out)
                self.assertNotIn(cannot(lang, swap), out)


if __name__ == "__main__":
    unittest.main()
