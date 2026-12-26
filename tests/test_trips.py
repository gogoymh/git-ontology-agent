"""A trip that is planned already, and two trips side by side. Amounts by hand from the demo's fares and hotels."""
import unittest

from goa.agent import Agent
from tests.say_and_check import check
from tests.spec_talk import Talk

BUSAN, DAEGU = "부산 출장 계획 짜줘", "대구 출장도 짜줘"     # 700,000 and 390,000 won


def budgets(talk):
    return {k: v for k, v in talk.values().items() if k.startswith("constraint.budget") and "#" not in k}


class OneTrip(unittest.TestCase):
    def test_what_it_costs_and_when(self):
        check(self, [((BUSAN, "총 얼마야?"), ["70만원"], None), ((BUSAN, "기차 몇 시야?"), ["08:00"], None),
                     ((BUSAN, "대구는?"), ["39만원"], None), ((BUSAN, "대구로 바꾸면 얼마야?"), ["39만원"], None)])

    def test_the_hotel_said_is_the_hotel(self):
        talk = Talk(self, BUSAN, "숙소 B로 바꿔줘")
        self.assertIn("숙소 B", talk.values()["plan.hotel"])
        self.assertIn("54만원", talk.values()["plan.total"])

    def test_no_total_without_a_hotel(self):
        total = Talk(self, BUSAN, "예산 30만원으로").values()["plan.total"]
        self.assertIn("46만원", total)
        self.assertNotIn("28만원", total)


    def test_what_forbids_or_takes_back_changes_nothing(self):
        check(self, [((BUSAN + " 예산 80만원", text), [], None) for text in
                     ("예산을 40만원으로 바꾸지 마", "숙소 A로 바꾸지 마", "대구로 바꾸려다 말았어")])

    def test_a_question_of_an_open_trip_answers_no_plan(self):
        talk = Talk(self)
        talk.submit(BUSAN)
        self.assertNotIn("70만원", talk.submit("부산까지 얼마나 걸려?"))


class TwoTrips(unittest.TestCase):
    def test_both_stay_on_main(self):
        """Asked for one after the other, or while the first is open; the conversation is opened again in between."""
        after = Talk(self, BUSAN, DAEGU)
        during = Talk(self)
        during.submit(BUSAN)
        during.submit(DAEGU)
        self.assertEqual(during.values("req/2")["trip.city"], "대구")
        during.agent = Agent(during.path, lang="ko")
        during.agent.run()
        for talk in (after, during):
            cities = {k: v for k, v in talk.values().items() if k.startswith("trip.city")}
            self.assertEqual(cities, {"trip.city": "부산", "trip.city@2": "대구"})

    def test_a_budget_of_neither_is_asked_about(self):
        """The case of the PRD: "예산을 50만 원으로 낮춰줘" with a trip to Busan (R1) and one to Daegu (R2)."""
        for reply, expected in (("부산이야", {"constraint.budget": "50만원"}), ("R1", {"constraint.budget": "50만원"}),
                                ("대구야", {"constraint.budget@2": "50만원"}), ("R2", {"constraint.budget@2": "50만원"})):
            with self.subTest(reply=reply):
                talk = Talk(self, BUSAN, DAEGU)
                before = talk.values()
                self.assertRegex(talk.say("예산을 50만 원으로 낮춰줘"), "R1.*R2")
                self.assertEqual(talk.values(), before)
                talk.say(reply)
                self.assertEqual(budgets(talk), expected)
                self.assertEqual((talk.values()["trip.city"], talk.values()["trip.city@2"]), ("부산", "대구"))

    def test_a_city_told_not_to_change_stays(self):
        check(self, [((BUSAN, DAEGU, "대구 예산을 30만원으로 바꾸지 마"), [], None)])

    def test_a_bare_city_moves_no_trip(self):
        check(self, [((BUSAN, DAEGU, "대구는?"), ["39만원"], None), ((BUSAN, DAEGU, "대구 쪽으로"), ["바꾼 것은 없습니다"], None),
                     ((BUSAN, DAEGU, "대구 일정 보여줘"), ["08:30"], None)])

    def test_one_goes_and_the_other_stays(self):
        values = Talk(self, BUSAN, DAEGU, "부산 출장은 취소됐어. 지워줘").values()
        self.assertEqual([v for k, v in values.items() if k.startswith("trip.city") and "#" not in k], ["대구"])


if __name__ == "__main__":
    unittest.main()
