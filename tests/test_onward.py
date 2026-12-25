"""What is asked next about finished work, amounts in another currency, sums said in one sentence, and long conversations."""
import os
import tempfile
import time
import unittest

from goa import onward, unplaced
from goa.agent import Agent
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"          # 200,000 before VAT, 220,000 with it


class Asked(unittest.TestCase):
    """Answers from what is stored: nothing on main changes."""

    def test_after_a_quote(self):
        talk = Talk(self, QUOTE)
        before = talk.values()
        for ask, *want in (("4명이 나눠 내면 한 사람당 얼마야?", "55,000"), ("11개월 할부로 하면 한 달에 얼마야?", "20,000"),
                           ("매달 이만큼 주문하면 1년에 얼마야?", "2,640,000"), ("계약금 40%면 얼마 먼저 내?", "88,000", "132,000"),
                           ("합계를 33만원에 맞춰줘", "37,500", "바꾸지 않았습니다"), ("이거 계산 틀린 거 같은데", "200,000", "20,000", "220,000"),
                           ("검산해줘", "8 × 25,000")):
            with self.subTest(ask=ask):
                said = talk.say(ask)
                for x in want:
                    self.assertIn(x, said)
                self.assertEqual(talk.values(), before)

    def test_in_english(self):
        talk = Talk(self, "Quote: 8 units at 25000 won each", lang="en")
        for ask, want in (("split it between 5 people", "44,000"), ("What if I pay it over 4 months?", "55,000"),
                          ("how much more is it if I order 12?", "110,000"), ("double check that for me", "220,000")):
            with self.subTest(ask=ask):
                self.assertIn(want, talk.say(ask))
        self.assertEqual(talk.values()["invoice.qty"], 8)

    def test_a_loan_paid_faster(self):
        talk = Talk(self, "대출 상환 계산: 대출금 1200만원, 금리 0%, 10년")   # 100,000 a month for 120 months
        self.assertIn("60개월", talk.say("매달 10만원씩 더 갚으면?"))
        self.assertEqual(talk.values()["loan.amount"], 12000000)

    def test_two_pieces_of_work(self):
        talk = Talk(self, QUOTE)
        talk.say("견적서: 수량 3개, 단가 50000원")                          # 165,000
        self.assertIn("385,000", talk.say("둘이 합치면 얼마야?"))
        self.assertRegex(talk.say("두 견적 중에 뭐가 싸?"), "^두 번째")
        said = talk.say("지금까지 한 거 다 보여줘")
        self.assertIn("220,000", said)
        self.assertIn("165,000", said)

    def test_a_sum_with_its_own_amount_is_not_about_the_work(self):
        self.assertIn("25,000", Talk(self, QUOTE).say("10만원을 4명이 나눠 내면 얼마야?"))


class Ordered(unittest.TestCase):
    def test_a_copy_is_work_of_its_own(self):
        talk = Talk(self, QUOTE)
        talk.say("견적서 하나 더 만들어줘. 수량만 30개로")
        self.assertEqual(sorted(v for k, v in talk.values().items() if k.startswith("invoice.total")), [220000, 825000])

    def test_a_price_in_steps(self):
        talk = Talk(self, QUOTE)                                           # 2 × 30,000 + 6 × 20,000 = 180,000
        self.assertIn("22,500", talk.say("첫 2개는 3만원이고 나머지는 2만원이야"))
        self.assertEqual(talk.values()["invoice.total"], 198000)


class Abroad(unittest.TestCase):
    def test_a_quote_in_its_own_currency(self):
        talk = Talk(self, "견적서: 수량 4개, 단가 50달러")
        self.assertEqual((talk.values()["invoice.total"], talk.values()["invoice.currency"]), (220, "USD"))
        self.assertNotRegex(talk.say("수량을 6개로 바꿔줘"), "₩|원")
        self.assertEqual(talk.values()["invoice.total"], 330)
        talk.say("단가를 5만원으로 바꿔줘")
        self.assertEqual((talk.values()["invoice.total"], talk.values()["invoice.currency"]), (330000, "KRW"))

    def test_two_currencies_are_not_mixed_without_a_rate(self):
        talk = Talk(self)
        self.assertIn("환율", talk.say("견적서: 수량 2개, 단가 90달러, 배송비 5000원"))
        self.assertEqual(talk.values(), {})


class Sums(unittest.TestCase):
    def test_nothing_is_stored(self):
        for ask, want in (("3kg에 12000원이랑 5kg에 18000원 중에 뭐가 싸?", "5kg"), ("4만원짜리 25% 할인 쿠폰 쓰면 얼마야?", "30,000"),
                          ("민수가 45000원 지영이 15000원 냈으면 어떻게 정산해?", "15,000"), ("1억2천만원의 10%는 얼마야?", "12,000,000")):
            with self.subTest(ask=ask):
                talk = Talk(self)
                self.assertIn(want, talk.say(ask))
                self.assertEqual(talk.values(), {})


class Long(unittest.TestCase):
    def test_what_another_process_wrote_is_read(self):
        path = os.path.join(tempfile.mkdtemp(), "c")
        one, two = (Agent(path, llm="offline", decision="local", lang="ko") for _ in range(2))

        def say(a, text):
            return " ".join(x.text for x in a.submit(text) + a.run())
        say(one, QUOTE)
        for a, b, count, total in ((two, one, 10, "275,000"), (one, two, 12, "330,000"), (two, one, 20, "550,000")):
            self.assertNotIn(total, say(b, "합계 얼마야?"))
            say(a, f"수량을 {count}개로 바꿔줘")
            self.assertIn(total, say(b, "합계 얼마야?"))
            self.assertIn(f"{(count + 2) * 27500:,}", say(b, f"만약 수량이 {count + 2}개면 합계는?"))

    def test_the_states_kept_are_of_the_work_there_is(self):
        talk = Talk(self, QUOTE)
        for i in range(12):
            talk.say(f"수량을 {i + 30}개로 바꿔줘")
        self.assertEqual(set(talk.agent._read_states), {"main"})

    def test_repeated_input_ends(self):
        talk = Talk(self, QUOTE, "지출 목록: 점심 9000원, 간식 3000원")
        readers = [onward._SHARE, onward._MONTHS, onward._YEAR, onward._FIRST, onward._CHECK, onward._FIT, onward._STEPS, onward._COPY, onward._GIST,
                   onward._BOTH, onward._RATE, onward._EXTRA, onward._ORDER]
        began = time.process_time()
        for piece in ("3명이 ", "1,0", "나눠 ", "첫 2개는 ", "매달 ", " ", "합계 3만 ", "first 2 ", "계산 틀린 ", "달러 3 "):
            text = (piece * 20000)[:20000]
            for r in readers:
                r.search(text)
            unplaced._abroad(text, lambda *_: True)
            for size in (190, 390, 20000):
                talk.say(text[:size])
        self.assertLess(time.process_time() - began, 20)


if __name__ == "__main__":
    unittest.main()
