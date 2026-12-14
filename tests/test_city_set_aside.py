"""A city changed into the one right after it ("부산을 대구로 바꿔줘") or turned down for it with a noun in between
("부산 출장 말고 대구 출장") is not the trip city. With no other city right after it, it stands."""
import unittest

from tests.test_city_from import Moved, cities
from tests.test_city_question import DAEGU, KO_DAEGU, KO_PLAN, KO_TRIP, Base

OBJECT = "부산을 대구로 바꿔줘"
NEGATED = "부산 출장 말고 대구 출장으로 바꿔줘"


class Object(Moved):
    def test_the_new_city_is_planned(self):
        for text in (OBJECT, "부산 출장을 대구 출장으로 바꿔줘", "부산 출장을 대구로 변경해줘", "부산을 대구로 바꿔줄래?"):
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_the_other_way_round(self):
        self.assertEqual(cities("대구를 부산으로 바꿔줘", "ko"), ["부산"])


class Negated(Moved):
    def test_the_new_city_is_planned(self):
        for text in (NEGATED, "부산 출장이 아니라 대구 출장으로 해줘", "부산 여행 말고 대구 여행으로 바꿔줘",
                     "부산 출장은 말고 대구로 바꿔줘"):
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_without_a_verb(self):
        for text in ("부산 출장 아니고 대구", "부산 출장지 말고, 대구", "부산 출장이 아니라 대구 출장이야"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["대구"])


class Cli(Base):
    def test_it_prints_the_daegu_plan(self):
        for text in (OBJECT, NEGATED):
            with self.subTest(text=text):
                out = self.cli(KO_TRIP, text, lang="ko")
                self.assertIn(KO_DAEGU, out)
                self.assertNotIn("출장지는 이미 부산", out)


class Kept(Base):
    def test_with_no_other_city_right_after_it_the_city_is_read(self):
        for text in ("부산 출장을 다음 주로 미뤄줘", "부산 출장을 잡고 대구로는 가지 마", "부산 을숙도 출장 일정 짜줘. 대구로는 안 가",
                     "부산 여행 말고 출장 일정 짜줘", "부산 여행 말고 출장으로 해줘, 대구는 안 가"):
            with self.subTest(text=text):
                self.assertEqual(cities(text, "ko"), ["부산"])

    def test_it_is_planned_for_busan(self):
        agent = self.agent("ko")
        agent.submit("부산 여행 말고 출장 일정 짜줘")
        got = agent.run()[-1]
        self.assertTrue(got.text.startswith(KO_PLAN), got.text)


if __name__ == "__main__":
    unittest.main()
