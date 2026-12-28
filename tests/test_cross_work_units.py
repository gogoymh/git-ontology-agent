"""Fixed unsafe combinations and compatible conversions through the conversation."""
import re
import unittest

from goa import Agent
from goa.ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, INVALID, IN_PROGRESS, Claim
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"
BMI = "BMI 계산: 키 160cm, 몸무게 64kg"
SPENT = "지출 목록: 숙박 90000원, 주차 6000원"
EN_QUOTE = "Invoice: 8 units at 25000 won"
EN_BMI = "BMI: height 160 cm, weight 64 kg"
EN_SPENT = "Expenses: hotel 90000, parking 6000"
TRAVEL = "Travel time: distance 150 km, speed 60 km/h"
MEETING = "Meeting cost: 5 people, 1 hour, hourly rate 30000 won"
USD = "Quote: 8 units at $25 each"

# (language, work, ask/link, whether the second work is still open)
BAD = (
    ("ko", (QUOTE, BMI), "둘이 합치면 얼마야?", False),
    ("ko", (QUOTE, BMI), "견적 합계랑 BMI 수치의 차이는?", False),
    ("ko", (QUOTE, BMI), "견적 단가를 BMI 수치로 해줘", False),
    ("ko", (SPENT, BMI), "BMI 수치를 지출 목록에 넣어줘", False),
    ("ko", (QUOTE, BMI), "견적 단가를 BMI 수치로 해줘", True),
    ("en", (EN_QUOTE, EN_BMI), "Add up the two totals", False),
    ("en", (EN_QUOTE, EN_BMI), "What is the difference between the invoice total and BMI index value?", False),
    ("en", (EN_QUOTE, EN_BMI), "Set the invoice unit price to the BMI index value", False),
    ("en", (EN_SPENT, TRAVEL), "Add the minutes in all to the expenses", True),
    ("en", (USD, EN_SPENT), "Add up the two totals", False),
    ("en", (USD, EN_SPENT), "Add the quote total to the expenses", False),
    ("en", (USD, EN_SPENT), "What is the difference between the quote total and expenses total?", False),
)


def unsafe_conversation(case, item):
    lang, (first, second), question, open_ = item
    talk = Talk(case, first, lang=lang)
    (talk.submit if open_ else talk.say)(second)
    before = (talk.head(), talk.values())
    said = talk.submit(question)
    immediate = (talk.head(), talk.values())
    talk.agent.run()
    return talk, said, before, immediate


class Units(unittest.TestCase):
    def test_incompatible_work_does_not_answer_or_store_a_number(self):
        for item in BAD:
            with self.subTest(question=item[2], open=item[3]):
                talk, said, before, immediate = unsafe_conversation(self, item)
                self.assertRegex(said, r"단위가 다르거나 확인되지|units differ or are unknown")
                self.assertNotRegex(said, r"\d")
                self.assertEqual(immediate, before)
                self.assertFalse(any(".link" in cid for cid in talk.values()))

    def test_convert_sum_difference_and_transfer_then_recompute(self):
        talk = Talk(self, TRAVEL, lang="en")
        talk.submit(MEETING)
        before = talk.head()
        answer = talk.submit("Add travel time minutes in all and meeting cost hours")
        self.assertIn("210 minutes", answer)
        self.assertIn("150 minutes", answer)
        self.assertIn("1 hour", answer)
        self.assertIn("still open", answer)
        self.assertEqual(talk.head(), before)
        talk.agent.run()
        self.assertIn("90 minutes", talk.say("What is the difference between travel time minutes in all and meeting cost hours?"))

        talk.say("Set the meeting cost hours to minutes in all")
        self.assertEqual(talk.values()["meetingcost.hours"], 2.5)
        self.assertEqual(talk.values()["meetingcost.total"], 375000)
        talk.say("Change the distance to 240 km")
        state = talk.agent.repo.read_state("main")
        self.assertEqual(state.get("meetingcost.total").value, 600000)
        self.assertEqual(state.get("meetingcost.hours").depends_on, ["traveltime.minutes"])

    def test_a_valid_waiting_link_keeps_the_unrelated_expenses(self):
        talk = Talk(self, SPENT)
        before = talk.agent.repo.read_state("main")
        talk.submit(QUOTE)
        talk.submit("견적 합계를 지출 목록에 넣어줘")
        talk.agent = Agent(talk.path, lang="ko")
        talk.agent.run()
        self.assertEqual(talk.values()["list1.total"], 316000)
        talk.say("견적 수량을 12개로 바꿔줘")
        after = talk.agent.repo.read_state("main")
        self.assertEqual(after.get("list1.total").value, 426000)
        linked = after.get("list1.a3")
        self.assertEqual((linked.status, linked.value, linked.depends_on), (CONFIRMED, 330000, ["invoice.total"]))
        self.assertEqual(after.get("list1.a3.link").source_ref, "invoice.total")
        for cid in ("list1.a1", "list1.a2"):
            self.assertEqual(after.get(cid), before.get(cid))
        self.assertFalse(talk.agent.open_tasks())

    def test_an_older_link_is_rechecked_when_its_source_changes(self):
        talk = Talk(self, QUOTE, BMI)
        with talk.agent.lock:
            state = talk.agent.repo.read_state("main")
            c = state.get("invoice.price")
            c.value, c.depends_on = 25, ["bmi.index"]
            state.put(Claim("invoice.price.link", CONSTRAINT, "BMI 수치", "req.2", source_ref="bmi.index"))
            talk.agent.repo.commit_state("main", state, "Fixture for a link saved by an older version", {})
        before = talk.head()
        self.assertNotIn(" + ", talk.say("모든 업무 결과를 합산해줘"))
        answer = talk.say("BMI 몸무게를 70kg으로 바꿔줘")
        self.assertIn("병합하지 않았습니다", answer)
        self.assertEqual(talk.head(), before)
        state = talk.agent.repo.read_state("req/4")
        self.assertEqual(state.get("bmi.index").value, 27.3)
        self.assertEqual(state.get("invoice.price").status, INVALID)
        self.assertEqual(state.get("invoice.total").status, INVALID)
        self.assertEqual(state.get("invoice.qty").value, 8)

    def test_an_older_pending_link_is_refused_when_the_source_arrives(self):
        talk = Talk(self, lang="ko")
        talk.submit(SPENT)
        talk.submit(BMI)
        with talk.agent.lock:
            ref = talk.agent.open_tasks()[0].branch
            state = talk.agent.repo.read_state(ref)
            items = state.get("list1.items")
            items.value += ", BMI 수치"
            items.source_ref += " 3"
            state.put(Claim("list1.a3", ASSUMPTION, None, "req.1", IN_PROGRESS, ["bmi.index"], "BMI 수치 금액"))
            state.put(Claim("list1.a3.link", CONSTRAINT, "BMI 수치", "req.1", source_ref="bmi.index"))
            talk.agent.repo.commit_state(ref, state, "Fixture for an incompatible link waiting for its source", {})
        talk.agent = Agent(talk.path, lang="ko")
        text = " ".join(a.text for a in talk.agent.run())
        self.assertIn("단위가 다르거나 확인되지", text)
        self.assertEqual(talk.values()["list1.total"], 96000)
        self.assertEqual(talk.values()["list1.items"], "숙박, 주차")
        self.assertFalse(any(cid in talk.values() for cid in ("list1.a3", "list1.a3.link")))
        self.assertFalse(talk.agent.open_tasks())

    def test_a_trip_has_no_total_to_add_until_its_plan_finishes(self):
        talk = Talk(self, QUOTE)
        talk.submit("다음 주 부산 출장 일정 짜줘")
        question = "부산 출장 합계와 견적 합계를 합산해줘"
        before = talk.head()
        self.assertIn("어떤 결과를 쓸지 확인할 수 없습니다", talk.submit(question))
        self.assertEqual(talk.head(), before)
        talk.agent.run()
        before = talk.head()
        answer = talk.say(question)
        self.assertIn("920,000원", answer)
        self.assertIn("700,000원", answer)
        self.assertEqual(talk.head(), before)

    def test_literal_formulas_and_untyped_formulas(self):
        talk = Talk(self, "Alpha value = 3 + 2", "Beta value = 4 * 3", lang="en")
        self.assertIn("17", talk.say("Add Alpha value and Beta value"))
        talk.say(EN_BMI)
        self.assertIn("units differ or are unknown", talk.say("Add the BMI index value and Alpha value"))
        talk.say(EN_QUOTE)
        talk.say("Custom total = revenue - cost, revenue 9000, cost 3000")
        self.assertIn("units differ or are unknown", talk.say("Add the invoice total and Custom total"))


if __name__ == "__main__":
    unittest.main()
