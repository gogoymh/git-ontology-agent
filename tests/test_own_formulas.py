"""Formulas of the user's own, plain sums, tables and analysis, and going back and forth. Expected values are worked out
by hand and written down."""
import csv
import io
import unittest

from goa import arith, calculator, tables
from goa.agent import Agent
from tests.spec_talk import NUMBERS, SPECS, Talk, request, skill

PROFIT = "이익 = 매출 - 원가, 매출 9000, 원가 3000"
QUOTE = "견적서: 수량 20개, 단가 15000원"


class Parser(unittest.TestCase):
    def test_values(self):
        for text, value in (("1 + 2 * 3", 7), ("(1 + 2) * 3", 9), ("-2 * -3", 6), ("10 / 4", 2.5), ("200 * 10%", 20), ("0.1 + 0.2", 0.3)):
            with self.subTest(text=text):
                self.assertEqual(calculator.answer(f"{text}는?", "ko") is not None, True)
                self.assertIn(format(value, ","), calculator.answer(f"{text}는?", "ko"))

    def test_limits(self):
        for text, why in (("(" * 40 + "1" + ")" * 40, "deep"), ("1+" * 3000 + "1", "long"), ("(1 + 2", "syntax"), ("1 + * 2", "syntax"),
                          ("__import__('os')", "syntax")):
            with self.subTest(why=why):
                with self.assertRaises(arith.ParseError) as e:
                    arith.parse(text)
                self.assertEqual(e.exception.args[0], why)


class Formulas(unittest.TestCase):
    def own(self, talk):
        state = talk.agent.repo.read_state("main")
        return {c.label: c.value for c in state if c.id.startswith("own.r") and "#" not in c.id}

    def test_worked_out_and_corrected(self):
        talk = Talk(self, PROFIT)
        self.assertEqual(self.own(talk), {"이익": 6000})
        talk.say("원가를 4000으로 바꿔줘")
        self.assertEqual(self.own(talk), {"이익": 5000})
        talk.say("이익률 = 이익 / 매출 * 100")
        talk.say("매출을 10000으로 바꿔줘")
        self.assertEqual(self.own(talk), {"이익": 6000, "이익률": 60})
        self.assertIn("매출 10,000 → 12,000", talk.say("매출이 12000이면?"))
        self.assertEqual(self.own(talk), {"이익": 6000, "이익률": 60})
        talk.say("방금 바꾼 거 되돌려줘")
        self.assertEqual(self.own(talk)["이익"], 5000)

    def test_over_the_result_of_other_work(self):
        talk = Talk(self, QUOTE, "순이익 = 합계 금액 - 200000")
        self.assertEqual(self.own(talk), {"순이익": 130000})
        talk.say("수량을 30개로 바꿔줘")
        self.assertEqual(self.own(talk), {"순이익": 295000})

    def test_beside_two_quotes(self):
        talk = Talk(self, QUOTE, "순이익 = 합계 금액 - 200000", "새 견적서: 수량 10개, 단가 15000원")
        self.assertIn("495,000", talk.say("두 견적서 합계를 더하면 얼마야?"))
        self.assertIn("495,000", talk.say("두 견적서를 다 합치면 얼마야?"))

    def test_after_a_restart(self):
        talk = Talk(self, PROFIT)
        talk.agent = Agent(talk.path, lang="ko")
        talk.say("원가를 4000으로 바꿔줘")
        self.assertEqual(self.own(talk), {"이익": 5000})

    def test_what_cannot_be_worked_out_is_asked_about(self):
        for text, said in (("A = B + 1, B = A + 1", "→"), ("비율 = 100 / 0", "0으로"), ("이익 = 매출 - 원가, 매출 100", "원가"),
                           ("이익 = (매출 - 원가, 매출 100, 원가 3", "괄호")):
            with self.subTest(text=text):
                talk = Talk(self)
                self.assertIn(said, talk.say(text))
                self.assertEqual(self.own(talk), {})


class PlainSums(unittest.TestCase):
    def test_answered_without_storing(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        for text, value in (("1234 곱하기 56은?", "69,104"), ("50000원의 부가세는?", "5,000"), ("120000원을 3명이 나누면?", "40,000"),
                            ("80에서 100으로 늘면 몇 % 증가야?", "25")):
            with self.subTest(text=text):
                self.assertIn(value, talk.say(text))
        self.assertEqual(talk.head(), head)

    def test_a_rate_from_outside_is_asked_for(self):
        got = calculator.answer("100달러는 원화로 얼마야?", "ko")
        self.assertIn("환율", got)

    def test_a_correction_is_not_taken_for_a_sum(self):
        self.assertEqual(Talk(self, QUOTE, "수량을 30개로 바꿔줘").values()["invoice.qty"], 30)


class Tables(unittest.TestCase):
    def test_every_spec(self):
        for name in SPECS:
            talk = Talk(self, request(name))
            values, head = talk.values(), talk.head()
            numbers = {skill(name).label(k): v for k, v in values.items() if type(v) in (int, float)}
            with self.subTest(spec=name):
                shown = talk.say("표로 정리해줘")
                rows = list(csv.reader(io.StringIO(talk.say("CSV로 뽑아줘"))))
                cells = {r[0]: r[1] for r in rows if len(r) > 1}
                for label, v in numbers.items():
                    self.assertIn(label, shown)
                    self.assertEqual(cells.get(label), str(v))
                self.assertEqual(talk.head(), head)

    def test_the_whole_answer(self):
        talk = Talk(self, QUOTE)
        self.assertIn("33,000", talk.say("합계의 10%는 얼마야?"))
        self.assertIn("82,500", talk.say("합계 값을 4로 나누면?"))
        said = talk.say("수량 10, 20, 30일 때 합계를 표로 보여줘")
        for v in ("165,000", "330,000", "495,000"):
            self.assertIn(v, said)
        said = talk.say("어떤 값이 합계에 가장 큰 영향을 줘?")
        self.assertIn("10%", said)

    def test_a_cell_is_no_formula(self):
        for text in ("=1+1", "+1", "-1+2", "@SUM(A1)"):
            self.assertFalse(tables.cell(text).lstrip('"').startswith(("=", "+", "-", "@")), text)


class BackAndForth(unittest.TestCase):
    def test_redo_and_first(self):
        talk = Talk(self, QUOTE, "수량을 30개로 바꿔줘", "방금 바꾼 거 되돌려줘")
        commits = len(talk.agent.repo.log("main", n=500))
        self.assertEqual(talk.values()["invoice.total"], 330000)
        talk.say("다시 적용해줘")
        self.assertEqual(talk.values()["invoice.total"], 495000)
        talk.say("단가를 2만원으로 바꿔줘")
        talk.say("처음 상태로 되돌려줘")
        self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.price"]), (20, 15000))
        self.assertGreater(len(talk.agent.repo.log("main", n=500)), commits)  # nothing of the history is dropped

    def test_help_and_small_talk(self):
        for lang, ask, thanks in (("ko", "뭘 할 수 있어?", "고마워"), ("en", "What can you do?", "Thanks")):
            talk = Talk(self, lang=lang)
            said = talk.say(ask)
            self.assertLessEqual(len(said), 1200)
            for name in SPECS:
                self.assertIn(SPECS[name]["title"][lang].lower(), said.lower())
            self.assertNotIn("처리할 수 없" if lang == "ko" else "can't handle", talk.say(thanks))

    def test_work_there_is_no_skill_for_points_at_what_there_is(self):
        self.assertIn("할 수 있는 일", Talk(self).say("고양이 사진 그려줘"))


if __name__ == "__main__":
    unittest.main()
