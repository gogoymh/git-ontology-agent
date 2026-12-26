"""Questions about work that is open or finished are answered from its values and never change them."""
import re
import unittest

from tests.spec_talk import NUMBERS, SPECS, Talk, near, request, skill

QUOTE = "견적서: 수량 20개, 단가 15000원"
LOAN = "대출 상환 계산: 대출금 3억원, 금리 4%, 30년"


def says(value, text):
    shown = [str(value)]
    if isinstance(value, (int, float)):
        shown += [format(value, ","), format(round(value, 2), ",")]
    return any(s in text for s in shown)


class WhatIfTest(unittest.TestCase):
    def test_every_number_of_every_spec(self):
        """A what-if gives what the same correction would really come to, and leaves the state as it was."""
        for i, (name, item) in enumerate(NUMBERS):
            open_ = i % 2 == 0  # open work and finished work in turn
            with self.subTest(input=item["id"], open=open_):
                s = skill(name)
                label = s.label(item["id"])
                asked = Talk(self)
                asked.agent.submit(request(name))
                if not open_:
                    asked.agent.run()
                ref = "req/1" if open_ else "main"
                head = asked.head(ref)
                value = near(asked.values(ref)[item["id"]], item)
                told = asked.submit(f"만약 {label} 값이 {value}이면 결과가 어떻게 돼?")
                self.assertEqual(asked.head(ref), head)
                asked.agent.run()
                before = asked.values()
                self.assertIn("그대로", told)
                asked.say(f"{label} 값을 {value}로 바꿔줘")
                real = asked.values()
                self.assertEqual(real[item["id"]], value)
                moved = [real[c] for c in s.work if real[c] != before[c]]
                self.assertTrue(not moved or any(says(v, told) for v in moved), told)

    def test_question_or_order(self):
        for text, quantity in (("30개면 어떻게 돼?", 20), ("수량이 30개라면 합계가 얼마야?", 20), ("수량이 30개야?", 20),
                               ("What if the quantity were 30?", 20), ("수량이 두 배면 얼마야?", 20),
                               ("30개로 바꿔줄래?", 30), ("괜찮으면 수량을 30개로 바꿔줘", 30),
                               ("If possible, can you change the quantity to 30?", 30)):
            with self.subTest(text=text):
                talk = Talk(self, QUOTE, text)
                self.assertEqual(talk.values()["invoice.qty"], quantity)

    def test_out_of_range_says_why(self):
        talk = Talk(self, QUOTE)
        self.assertIn("0 이상", talk.say("수량이 -5개면 어떻게 돼?"))
        self.assertEqual(talk.values()["invoice.qty"], 20)

    def test_a_goal_for_a_result_is_not_an_input(self):
        talk = Talk(self, QUOTE)
        before = talk.values()
        self.assertIn("합계 금액", talk.say("합계를 100만원 이하로 맞추려면?"))
        self.assertIn("소계", talk.say("소계를 10만원 줄여줘"))
        self.assertEqual(talk.values(), before)

    def test_trip(self):
        talk = Talk(self, "부산 출장 1박 2일 준비해줘")
        head = talk.head()
        self.assertIn("동대구", talk.say("만약 대구면?"))
        self.assertIn("예산 안 숙소 없음", talk.say("예산이 30만원이면 어떻게 돼?"))
        self.assertEqual(talk.head(), head)


class WhyTest(unittest.TestCase):
    def test_every_result_names_what_it_is_built_on(self):
        for name in SPECS:
            s = skill(name)
            talk = Talk(self, request(name))
            held, head = talk.values(), talk.head()
            for cid, work in s.work.items():
                with self.subTest(result=cid):
                    told = talk.say(f"{s.label(cid)} 값이 왜 이렇게 나왔어?")
                    for dep in filter(held.__contains__, work.get("depends_on", [])):   # one with no default and not said is no part of it
                        self.assertIn(s.label(dep), told)
                        if isinstance(held[dep], (int, float)):
                            self.assertTrue(says(held[dep], told), told)
            self.assertEqual(talk.head(), head)

    def test_where_a_value_came_from(self):
        talk = Talk(self, QUOTE)
        self.assertIn("첫 번째 요청", talk.say("단가가 왜 15000원이야?"))
        self.assertIn("기본값", talk.say("할인율은 왜 0이야?"))


class CompareAndLimitTest(unittest.TestCase):
    def test_compare(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        told = talk.say("수량 30개랑 40개 비교해줘")
        self.assertIn("495,000", told)
        self.assertIn("660,000", told)
        told = Talk(self, LOAN).say("금리 3%랑 5% 비교해줘")
        self.assertIn("1,264,812", told)
        self.assertIn("1,610,465", told)
        self.assertEqual(talk.head(), head)

    def test_compare_options(self):
        told = Talk(self, "행사 60명 준비해줘").say("루프톱이랑 A홀 비교해줘")
        self.assertIn("루프톱(50석)에 60명 수용 불가", told)
        self.assertIn("A홀(80석)에 60명 수용 가능", told)

    def test_furthest_value(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        for text, value, there, next_ in (
                ("합계를 100만원 이하로 맞추려면 수량이 몇 개까지 가능해?", "60", "990,000", "1,006,500"),
                ("수량 몇 개면 합계가 200만원 이상이야?", "122", "2,013,000", "1,996,500"),
                ("How many units keep the total under 1,000,000 won?", "60", "990,000", "1,006,500")):
            with self.subTest(text=text):
                told = talk.say(text)
                self.assertRegex(told, r"(?<![\d,])%s(?![\d,]*\d)" % value)
                self.assertIn(there, told)
                self.assertIn(next_, told)
        self.assertEqual(talk.head(), head)

    def test_no_answer_is_said(self):
        self.assertIn("맞출 수 없습니다", Talk(self, "견적서: 수량 0개, 단가 15000원").say("합계가 100만원 이상이려면 단가가 얼마여야 해?"))

    def test_a_result_that_goes_both_ways_has_no_limit(self):
        from goa.inquiry import _NoAnswer, _furthest, _Words, _finish
        from goa.ontology import State
        from goa.specskill import SpecSkill
        s = SpecSkill({"name": "hump", "title": "Hump", "triggers": ["hump"], "inputs": [
            {"id": "hump.x", "type": "Constraint", "label": "x", "default": 5, "parse": "number", "keywords": ["x"],
             "min": 0, "max": 100}], "claims": [
            {"id": "hump.y", "type": "Decision", "label": "y", "depends_on": ["hump.x"],
             "value": {"mul": [{"ref": "hump.x"}, {"sub": [100, {"ref": "hump.x"}]}]}}]}, "en")
        state = _finish(s, State(s.interpret("hump", "req.1", State(), 1)))
        with self.assertRaisesRegex(_NoAnswer, "both up and down"):
            _furthest(s, state, "hump.x", "hump.y", 900, False, _Words("en"))


class HistoryTest(unittest.TestCase):
    def test_original_and_changes(self):
        talk = Talk(self, QUOTE, "수량을 30개로 바꿔줘")
        head = talk.head()
        self.assertIn("20", talk.say("원래 수량이 몇 개였어?"))
        told = talk.say("지금까지 뭐가 바뀌었어?")
        for value in ("20", "30", "330,000", "495,000"):
            self.assertIn(value, told)
        self.assertEqual(talk.head(), head)

    def test_an_earlier_piece_of_work(self):
        talk = Talk(self, QUOTE, "새 견적서: 수량 5개, 단가 1000원")
        head = talk.head()
        self.assertIn("330,000", talk.say("첫 번째 견적서 합계가 얼마였지?"))
        self.assertIn("5,500", talk.say("두 번째 견적서 합계가 얼마였지?"))
        self.assertEqual(talk.head(), head)

    def test_nothing_changed(self):
        self.assertIn("바뀐 값이 없습니다", Talk(self, QUOTE).say("뭐가 바뀌었어?"))

    def test_a_name_that_says_before(self):
        """"사무실 이전" is a move, not "before"."""
        told = Talk(self, request("office")).say("이전 계획이 왜 이렇게 나왔어?")
        self.assertTrue(re.search("근거", told), told)


class ValueTest(unittest.TestCase):
    def test_every_digit_and_where_it_came_from(self):
        talk = Talk(self, LOAN)
        told = talk.say("월 이율이 얼마야?")
        self.assertIn("0.00333333333333", told)
        self.assertIn("첫 번째 요청", told)

    def test_called_by_one_word_of_its_name(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        self.assertIn("330,000", talk.say("견적 합계 얼마야?"))
        self.assertEqual(talk.head(), head)


class ReadOnlyTest(unittest.TestCase):
    def test_a_question_beside_a_waiting_one(self):
        talk = Talk(self, LOAN, "금리를 10% 올려줘")
        talk.say("만약 상환 기간이 20년이면?")
        self.assertEqual((talk.values()["loan.rate"], talk.values()["loan.years"]), (4, 30))


if __name__ == "__main__":
    unittest.main()
