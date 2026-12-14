"""A city a request ends on leaving out or calling off ("부산 빼줘, 대구로", "부산은 취소해줘. 대구로 잡아줘") is not
the trip city when another one follows marked as where the trip goes. With no such city it stands, and a stop
that names the trip still cancels it."""
import unittest

from tests.test_city_from import Moved, cities
from tests.test_city_question import KO_DAEGU, KO_PLAN, KO_TRIP, Base

OUT = "부산 빼줘, 대구로"
OFF = "부산은 취소해줘. 대구로 잡아줘"


class Korean(Moved):
    def test_the_new_city_is_planned(self):
        for text in (OUT, OFF, "부산 빼주세요. 대구로 가요", "부산 출장 취소해줘, 대구 출장으로 잡아줘"):
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_the_other_way_round(self):
        for text in ("대구 빼줘, 부산으로", "대구는 취소해줘. 부산으로 잡아줘"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["부산"])


class Cli(Base):
    def test_it_prints_the_daegu_plan(self):
        for text in (OUT, OFF):
            with self.subTest(text=text):
                out = self.cli(KO_TRIP, text, lang="ko")
                self.assertIn(KO_DAEGU, out)
                self.assertNotIn("출장지는 이미 부산", out)


class Kept(Base):
    def test_with_no_other_city_marked_after_it_the_city_is_read(self):
        for text in ("부산 빼줘", "부산 빼줘, 일정 짜줘", "부산 숙소 빼줘, 대구 사람이랑 가", "부산 취소해줘 대구도"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["부산"])

    def test_it_is_planned_for_busan(self):
        agent = self.agent("ko")
        agent.submit("부산 빼줘, 일정 짜줘")
        got = agent.run()[-1]
        self.assertTrue(got.text.startswith(KO_PLAN), got.text)

    def test_a_stop_still_cancels_the_trip(self):
        for text in ("부산 출장 취소해줘", "부산은 취소해줘"):
            with self.subTest(text=text):
                agent = self.agent("ko", KO_TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k4")
                self.assertEqual(agent.open_tasks(), [])


if __name__ == "__main__":
    unittest.main()
