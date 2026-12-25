"""Functions, powers and conditions in formulas, and sums over lists, growth and days asked for in one sentence."""
import datetime
import time
import unittest

from goa import arith, calculator, stats
from tests.spec_talk import Talk


def value(text):
    return arith.tidy(arith.exact(arith.parse(text)))


def told(text, lang="ko"):
    return calculator.answer(text, lang) or stats.answer(text, lang) or ""


class Arithmetic(unittest.TestCase):
    def test_powers(self):
        for text, want in (("2 ^ 3 ^ 2", 512), ("(2 ^ 3) ^ 2", 64), ("-3 ^ 2", -9), ("(-3) ^ 2", 9), ("2 ** -2", 0.25), ("16 ^ 0.5", 4), ("0 ^ 0", 1), ("5 * 2 ^ 3", 40)):
            with self.subTest(text=text):
                self.assertEqual(value(text), want)

    def test_functions(self):
        for text, want in (("max(3, 9, 4)", 9), ("min(1,200, 90)", 90), ("round(2.5)", 3), ("round(-2.5)", -3), ("round(3.14159, 2)", 3.14), ("ceil(4.1)", 5),
                           ("floor(-1.5)", -2), ("abs(3 - 10)", 7), ("sqrt(81)", 9), ("if(2 >= 2, 5, 6)", 5), ("if(1 > 2, 5, 6)", 6), ("올림(7 / 2)", 4), ("최솟값(8, 3) + 1", 4)):
            with self.subTest(text=text):
                self.assertEqual(value(text), want)

    def test_refused(self):
        for text, why in (("9^9^9^9", "big"), ("999999999 ^ 999999999", "big"), ("(-8) ^ 0.5", "root"), ("max()", "syntax"), ("if(1, 2)", "syntax"),
                          ("max(1, 2", "syntax"), ("round(1, 99)", "syntax"), ("max(" * 25 + "1" + ")" * 25, "deep")):
            with self.subTest(text=text[:20]):
                begun = time.perf_counter()
                with self.assertRaises(arith.ParseError) as e:
                    arith.exact(arith.parse(text))
                self.assertEqual(e.exception.args[0], why)
                self.assertLess(time.perf_counter() - begun, 1)
        with self.assertRaises(ZeroDivisionError):
            arith.exact(arith.parse("0 ^ -1"))


class Formulas(unittest.TestCase):
    def last(self, *said, lang="ko"):
        got = Talk(self, *said, lang=lang).values()
        return [v for c, v in got.items() if c.startswith("own.r") and "#" not in c][-1]

    def test_kept_and_corrected(self):
        fee = "배송비 = 주문액이 50000 이상이면 0, 아니면 3000. 주문액 20000"
        self.assertEqual(self.last(fee), 3000)
        self.assertEqual(self.last(fee, "주문액을 50000으로 바꿔줘"), 0)
        self.assertEqual(self.last("상자 = ceil(수량 / 12), 수량 100"), 9)
        self.assertEqual(self.last("잔액 = max(예산 - 지출, 0), 예산 700, 지출 900", "지출을 450으로 바꿔줘"), 250)
        self.assertEqual(self.last("tip = bill * 10% if bill is at least 100, else 5; bill 250", lang="en"), 25)

    def test_a_formula_written_again(self):
        talk = Talk(self, "세금 = 소득 * 20%, 소득 6000", "세금 계산식을 소득 * 5%로 바꿔줘")
        got = talk.values()
        self.assertEqual(300, [v for c, v in got.items() if c.startswith("own.r") and "#" not in c][-1])

    def test_one_too_large_stores_no_number(self):
        talk = Talk(self, "가 = 나 ^ 나, 나 88888888")
        self.assertFalse([v for v in talk.values().values() if isinstance(v, (int, float)) and v > 1e15])


class Sentences(unittest.TestCase):
    def test_lists(self):
        for text, want in (("4, 8, 15, 16, 23, 42의 중앙값은?", "15.5"), ("5, 1, 9의 최솟값은?", "1입니다"), ("점수 70, 80, 90의 평균과 최댓값은?", "80입니다. 최댓값은 90"),
                           ("2, 4, 4, 4, 5, 5, 7, 9의 표준편차는?", "표준편차는 2입니다(모집단"), ("100,200,300의 합계는?", "600"),
                           ("월급이 200, 250, 300만원이야. 평균은?", "2,500,000원"), ("방문자가 1분기 200, 2분기 250, 3분기 200이야. 증가율은?", "2분기 25%, 3분기 -20%")):
            with self.subTest(text=text):
                self.assertIn(want, told(text))
        self.assertIn("6.5", told("What is the median of 3, 9, 4 and 100?", "en"))

    def test_powers_and_growth(self):
        for text, want in (("3의 5승은?", "243"), ("루트 225는?", "15"), ("7의 제곱은?", "49"), ("200만원을 연 10% 복리로 3년 굴리면 얼마야?", "2,662,000원"),
                           ("월 매출 800만원이 매달 5%씩 줄면 2개월 뒤 매출은?", "7,220,000원"), ("일당 12만원으로 5일 일하면 얼마야?", "600,000원"), ("8의 77777777승은?", "너무 커서")):
            with self.subTest(text=text):
                self.assertIn(want, told(text))

    def test_days_say_which_day_they_count_from(self):
        today = datetime.date.today()
        for text, days in (("오늘부터 45일 뒤는?", 45), ("지금부터 2주 뒤는 며칠이야?", 14), ("오늘부터 10일 전은?", -10), ("What date is 30 days from today?", 30)):
            with self.subTest(text=text):
                said = told(text, "en" if text.isascii() else "ko")
                self.assertIn((today + datetime.timedelta(days)).isoformat(), said)
                self.assertIn(today.isoformat(), said)

    def test_other_messages_are_left_alone(self):
        for text in ("3주 뒤에 회의 잡아줘", "수량 100, 단가 200으로 바꿔줘", "단가 100, 수량 20 합계는?", "회의가 3일 뒤야", "평균 단가를 200으로 바꿔줘"):
            with self.subTest(text=text):
                self.assertEqual(told(text), "")


if __name__ == "__main__":
    unittest.main()
