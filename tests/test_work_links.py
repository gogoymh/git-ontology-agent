"""A value of one piece of work that follows the result of another. Expected values are worked out by hand."""
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"        # 220,000 with VAT
SPENT = "지출 목록: 숙박 90000원, 주차 6000원"
PUT_IN = "견적 합계를 지출 목록에 넣어줘"
A = (QUOTE, SPENT, PUT_IN)                      # 316,000
PRICE = (SPENT, "견적서: 수량 5개, 단가 1000원", "견적 단가를 지출 합계로 해줘")      # 5 x 96,000 x 1.1 = 528,000


class Links(unittest.TestCase):
    def test_a_result_flows_on(self):
        check(self, [
            ((*A, "지출 합계 얼마야?"), [number(316000)], None),
            ((*A, "견적 수량을 12개로 바꿔줘", "지출 합계 얼마야?"), [number(426000)], None),
            ((*A, "견적 수량을 12개로 바꿔줘", "되돌려줘", "지출 합계 얼마야?"), [number(316000)], None),
            ((*A, "견적 합계는 지출 목록에서 빼줘", "지출 합계 얼마야?"), [number(96000)], None),
            ((*A, "만약 견적 수량이 12개면 지출 합계는?"), [number(426000)], None),
            ((*PRICE, "견적 합계 얼마야?"), [number(528000)], None),
            ((*PRICE, "숙박을 10만원으로 바꿔줘"), [], {"invoice.price": 106000, "invoice.total": 583000}),
        ])

    def test_a_value_said_outright_cuts_the_link(self):
        talk = Talk(self, *PRICE, "견적 단가를 2만원으로 바꿔줘", "숙박을 10만원으로 바꿔줘")
        self.assertEqual((talk.values()["invoice.price"], talk.values()["invoice.total"]), (20000, 110000))

    def test_a_circle_is_refused(self):
        talk = Talk(self, *A)
        head, before = talk.head(), talk.values()
        self.assertRegex(talk.say("견적 단가를 지출 합계로 해줘"), r"서로|순환|돌고|맞물")
        self.assertEqual((talk.head(), talk.values()), (head, before))

    def test_only_what_leans_on_it_is_worked_out_again(self):
        talk = Talk(self, *A)
        claims = lambda: {c.id: c for c in talk.agent.repo.read_state("main")}  # noqa: E731
        first = claims()
        self.assertTrue([c for c in first.values() if c.id.startswith("list") and "invoice.total" in c.depends_on])
        talk.say("견적 수량을 12개로 바꿔줘")
        after = claims()
        kept = [k for k, c in first.items() if c.value in (90000, 6000)]
        self.assertEqual(len(kept), 2)
        for k in kept:
            self.assertEqual((after[k].value, after[k].from_, after[k].at), (first[k].value, first[k].from_, first[k].at))

    def test_english(self):
        check(self, [(("Invoice: 8 units at 25000 won", "Expenses: hotel 90000, parking 6000", "Add the invoice total to the expenses", "What is the expenses total?"), [number(316000)], None)], "en")


if __name__ == "__main__":
    unittest.main()
