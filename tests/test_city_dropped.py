"""A city left out or called off ("부산 빼고 대구", "부산 취소하고 대구 출장 잡아줘", "skip Busan, go to Daegu",
"drop Busan for Daegu") is not the trip city when another one follows. With no other city after it, it stands,
and a stop that names the trip still cancels it."""
import unittest

from tests.test_city_from import Moved, cities
from tests.test_city_question import DAEGU, KO_DAEGU, KO_PLAN, KO_TRIP, PLAN, TRIP, Base

OUT = "부산 빼고 대구"
OFF = "부산 취소하고 대구 출장 잡아줘"
SKIP = "skip Busan, go to Daegu"
DROP = "drop Busan for Daegu"
FORGET = "forget Busan, plan Daegu"
CANCEL = "cancel the Busan trip and plan a Daegu trip"


class Korean(Moved):
    def test_the_new_city_is_planned(self):
        for text in (OUT, OFF, "부산은 빼고 대구로 가자", "부산 출장 취소하고 대구로 잡아줘"):
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_the_other_way_round(self):
        for text in ("대구 빼고 부산", "대구 출장 취소하고 부산 출장 잡아줘"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["부산"])


class English(Moved):
    def test_the_new_city_is_planned(self):
        for text in (SKIP, DROP, FORGET, CANCEL, "cancel Busan, go to Daegu", "forget about Busan, let's go to Daegu",
                     "Drop the trip to Busan and plan a Daegu trip", "skip going to Busan, do Daegu"):
            with self.subTest(text=text):
                self.moves("en", text)

    def test_the_other_way_round(self):
        for text in ("drop Daegu for Busan", "skip Daegu, go to Busan"):
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Busan"])


class Cli(Base):
    def test_it_prints_the_daegu_plan(self):
        for lang, trip, plan, already, texts in (
                ("ko", KO_TRIP, KO_DAEGU, "출장지는 이미 부산", (OUT, OFF)),
                ("en", TRIP, DAEGU, "already Busan", (SKIP, DROP, FORGET, CANCEL))):
            for text in texts:
                with self.subTest(text=text):
                    out = self.cli(trip, text, lang=lang)
                    self.assertIn(plan, out)
                    self.assertNotIn(already, out)


class Kept(Base):
    def test_with_no_other_city_after_it_the_city_is_read(self):
        for lang, city, texts in (
                ("ko", "부산", ("부산 빼고 일정 짜줘", "부산 출장 취소하고 다시 잡아줘")),
                ("en", "Busan", ("skip the Busan hotel", "drop the Busan trip", "forget Busan",
                                 "don't skip Busan, skip Daegu", "please do not drop Busan for Daegu"))):
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(cities(text, lang), [city])

    def test_it_is_planned_for_busan(self):
        for lang, plan, text in (("ko", KO_PLAN, "부산 빼고 일정 짜줘"), ("en", PLAN, "skip the Busan hotel")):
            with self.subTest(text=text):
                agent = self.agent(lang)
                agent.submit(text)
                got = agent.run()[-1]
                self.assertTrue(got.text.startswith(plan), got.text)

    def test_a_stop_still_cancels_the_trip(self):
        for lang, trip, text in (("en", TRIP, "cancel the Busan trip"), ("ko", KO_TRIP, "부산 출장 취소해줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, trip)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k4")
                self.assertEqual(agent.open_tasks(), [])


if __name__ == "__main__":
    unittest.main()
