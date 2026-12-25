"""Values that follow a rule, rounding, questions asked backwards, deleting, names and loans (GOA-35)."""
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"       # 220,000 with VAT
RULE = "수량이 40개 이상이면 할인 5% 적용해줘"
LOAN = "대출 상환 계산: 대출금 2억원, 금리 3%, 20년"
SPENT = "지출 목록: 책 21000원, 버스 4500원"


class Rules(unittest.TestCase):
    def test_a_rule_applies_and_lets_go(self):
        check(self, [((QUOTE, RULE), [], {"invoice.qty": 8, "invoice.discount": 0, "invoice.total": 220000}),
                     ((QUOTE, RULE, "수량을 40개로 바꿔줘"), [number(1045000)], {"invoice.discount": 5}),
                     ((QUOTE, RULE, "수량을 39개로 바꿔줘"), [number(1072500)], {"invoice.discount": 0}),
                     ((QUOTE, RULE, "수량을 40개로 바꿔줘", "수량을 10개로 바꿔줘"), [number(275000)], {"invoice.discount": 0}),
                     ((QUOTE, RULE, "수량을 40개로 바꿔줘", "되돌려줘"), [], {"invoice.qty": 8, "invoice.discount": 0}),
                     ((QUOTE, RULE, "만약 수량이 40개면 합계는?"), [number(1045000)], None),
                     ((QUOTE, RULE, "그 조건은 없애줘", "수량을 40개로 바꿔줘"), [number(1100000)], {"invoice.discount": 0}),
                     ((QUOTE, RULE, "적용 중인 규칙 보여줘"), ["40", "5"], None)])


class RoundingAndBackwards(unittest.TestCase):
    def test_rounding(self):
        odd = "견적서: 수량 10개, 단가 26480원"
        check(self, [((odd, "단가를 천원 단위로 반올림해줘"), [], {"invoice.price": 26000}),
                     ((odd, "단가를 100원 단위로 올림해줘"), [], {"invoice.price": 26500}),
                     ((odd, "합계를 만원 단위로 내림하면?"), [number(290000)], None)])     # 291,280

    def test_backwards(self):
        check(self, [((QUOTE, "합계가 최소 30만원이 되려면 수량 몇 개야?"), [r"(?<!\d)11(?!\d)", number(302500)], None),
                     ((QUOTE, "합계가 30만원을 넘지 않으려면 수량은 몇 개까지야?"), [r"(?<!\d)10(?!\d)", number(275000)], None),
                     ((QUOTE, "수량을 12개로 바꿔줘", "바꾸기 전이랑 얼마나 차이나?"), [number(110000)], None),
                     ((QUOTE, "수량을 12개로 바꿔줘", "처음보다 합계가 몇 % 늘었어?"), ["50 ?%"], None),
                     ((QUOTE, "합계를 한글로 써줘"), ["이십이만"], None),
                     ((QUOTE, "부가세 없이 해줘"), [number(200000)], {"invoice.vat": 0})])

    def test_a_loan(self):
        # 200,000,000 at 3% over 240 months: 1,109,195 a month; the first month's interest is 500,000
        check(self, [((LOAN, "첫 달 이자는 얼마야?"), [number(500000)], None)])


class DeletingAndNames(unittest.TestCase):
    def test_deleted_work_is_gone_and_comes_back(self):
        talk = Talk(self, QUOTE)
        before, commits = talk.values(), len(talk.agent.repo.log("main", n=500))
        talk.say("견적 삭제해줘")
        self.assertFalse([k for k in talk.values() if k.startswith("invoice.") and "#" not in k])
        self.assertNotIn("220,000", talk.say("합계 얼마야?"))
        talk.say("되돌려줘")
        self.assertEqual({k: v for k, v in talk.values().items() if k in before}, before)
        self.assertGreater(len(talk.agent.repo.log("main", n=500)), commits)   # nothing is rewritten

    def test_one_of_two(self):
        talk = Talk(self, QUOTE, "급여 계산: 기본급 300만원", "견적은 지워줘")
        self.assertFalse([k for k in talk.values() if k.startswith("invoice.") and "#" not in k])
        self.assertEqual(talk.values()["payroll.net"], 2910000)

    def test_names(self):
        check(self, [((SPENT, "책을 교재로 이름 바꿔줘", "교재 얼마야?"), [number(21000)], None),
                     (("가온 견적: 수량 3개, 단가 20000원", "나래 견적: 수량 5개, 단가 20000원", "가온 견적 합계는?"), [number(66000)], None),
                     (("가온 견적: 수량 3개, 단가 20000원", "나래 견적: 수량 5개, 단가 20000원", "가온 견적 수량을 4개로 바꿔줘", "나래 견적 합계는?"), [number(110000)], None)])

        check(self, [(("Quote for Orion: 3 units at 20000 won each", "Quote for Vega: 5 units at 20000 won each", "What is the total of the Orion quote?"), [number(66000)], None)], lang="en")

    def test_the_title_of_the_work_picks_the_piece(self):
        """"환불" begins no work by itself, and once left "the first refund" to the last one."""
        ask = "환불 계산: 결제액 5만원, 이용일 10일, 전체 50일"
        after = Talk(self, ask, "새 " + ask, "첫 번째 환불의 결제액을 6만원으로 바꿔줘").values()
        self.assertEqual((after["refund.paid@1"], after["refund.paid"]), (60000, 50000))


class NamedByTheWorkThereIs(unittest.TestCase):
    """A word that begins other work, said of a value of the work there is."""

    def test_a_condition_is_no_new_work(self):
        for open_ in (True, False):
            with self.subTest(open=open_):
                talk = Talk(self)
                talk.agent.submit("퇴직금 계산: 월급 200만원, 근속 5년")
                if not open_:
                    talk.agent.run()
                talk.say("월급을 220만원으로 바꿔줘")
                values = talk.values()
                self.assertEqual((values["severance.pay"], values["severance.amount"]), (2200000, 11000000))
                self.assertFalse([k for k in values if k.startswith("payroll.")])

    def test_an_amount_in_another_unit(self):
        after = Talk(self, "콘크리트 계산: 가로 6m, 세로 5m, 두께 10cm", "두께를 5cm 늘려줘", "가로를 2m 줄여줘").values()
        self.assertEqual((after["concrete.depth"], after["concrete.width"], after["concrete.volume"]), (0.15, 4, 3))


if __name__ == "__main__":
    unittest.main()
