"""A city the message replaces ("부산 대신 대구로", "change Busan to Daegu", "replace Busan with Daegu") is not
the trip city: only the one that takes its place is read. With no other city to take it, the first one stands."""
import unittest

from tests.test_city_from import Moved, cities
from tests.test_city_question import DAEGU, KO_DAEGU, KO_PLAN, KO_SAMPLE, KO_TRIP, PLAN, TRIP, Base


class Korean(Moved):
    TEXTS = ("부산 대신 대구로 바꿔줘", "부산 대신에 대구로 바꿔줘", "출장지를 부산 대신 대구로 변경해줘",
             "부산 출장 대신 대구 출장으로 바꿔줘", "부산 대신 대구로 바꿔줄래?")

    def test_the_new_city_is_planned(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_cli(self):
        out = self.cli(KO_TRIP, "부산 대신 대구로 바꿔줘", lang="ko")
        self.assertIn(KO_DAEGU, out)
        self.assertNotIn("출장지는 이미 부산", out)


class English(Moved):
    TEXTS = ("change Busan to Daegu", "replace Busan with Daegu", "Change the city Busan to Daegu",
             "change the Busan trip to Daegu", "switch Busan to Daegu", "swap Busan for Daegu",
             "Can you change Busan to Daegu?", "Can you replace Busan with Daegu?")

    def test_the_new_city_is_planned(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.moves("en", text)

    def test_cli(self):
        for text in ("change Busan to Daegu", "replace Busan with Daegu"):
            with self.subTest(text=text):
                out = self.cli(TRIP, text)
                self.assertIn(DAEGU, out)
                self.assertNotIn("already Busan", out)


class Reversed(Base):
    def test_only_the_city_that_takes_its_place_is_read(self):
        for text in ("대구 대신 부산으로", "대구 대신 부산으로 바꿔줘", "대구 대신 부산"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["부산"])
        for text in ("change Daegu to Busan", "replace Daegu with Busan"):
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Busan"])

    def test_a_daegu_trip_becomes_a_busan_trip(self):
        agent = self.agent("ko", "다음 주 대구 출장 일정 짜줘")
        [got] = agent.submit("대구 대신 부산으로")
        self.assertEqual(got.relation, "k2")
        last = agent.run()[-1]
        self.assertTrue(last.text.startswith(KO_PLAN[:-len(KO_SAMPLE)]), last.text)
        self.assertEqual(self.held(agent, "main")["trip.city"], "부산")


class Kept(Base):
    def test_with_no_other_city_the_city_is_read(self):
        for lang, text in (("en", "change the Busan trip to next week"), ("en", "change Busan to next week"),
                           ("en", "replace the Busan hotel with a cheaper one"),
                           ("en", "change the Busan hotel to one far from the station"),
                           ("ko", "부산으로 대신 가줘"), ("ko", "부산 대신동 출장 일정 짜줘")):
            with self.subTest(text=text):
                self.assertEqual(cities(text, lang), ["부산" if lang == "ko" else "Busan"])

    def test_it_is_planned_for_busan(self):
        for lang, text in (("en", "change the Busan trip to next week"), ("ko", "부산으로 대신 가줘")):
            with self.subTest(text=text):
                agent = self.agent(lang)
                agent.submit(text)
                got = agent.run()[-1]
                self.assertTrue(got.text.startswith(KO_PLAN if lang == "ko" else PLAN), got.text)


if __name__ == "__main__":
    unittest.main()
