"""A change and a question in one message, doubts, and conditions on a part of the units. Expected values by hand."""
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 12개, 단가 30000원"        # 396,000 with VAT
PLAN = "일정: 설계 2일, 제작 5일, 검수 3일, 시작일 2027년 3월 1일"      # ends on 2027-03-10
TODO = "할 일: 빨래, 장보기, 청소"


class ChangesAndQuestions(unittest.TestCase):
    def test_the_number_of_the_question_is_no_value(self):
        check(self, [
            ((QUOTE, "수량 18개로 바꾸고 총액이 60만원 넘는지 알려줘"), ["넘지 않습니다", number(594000)], {"invoice.qty": 18, "invoice.price": 30000, "invoice.total": 594000}),
            ((PLAN, "제작 8일로 바꾸고 3월 12일 전에 끝나는지 알려줘"), ["2027-03-13"], {"list1.d2": 8, "list1.start": "2027-03-01", "list1.end": "2027-03-13"}),
        ])
        check(self, [(("Quote: 12 units at 30000 won each", "make it 18 units and tell me whether the total is over 600000"), [number(594000)], {"invoice.qty": 18, "invoice.price": 30000, "invoice.total": 594000})], "en")

    def test_a_condition_said_with_a_change_is_judged_once(self):
        """540,000 + VAT = 594,000 is over 500,000, so 5% comes off: 513,000 + 51,300."""
        check(self, [((QUOTE, "수량 18개로 하고 총액이 50만원 넘으면 할인 5% 넣어줘"), ["한 번만"], {"invoice.qty": 18, "invoice.discount": 5, "invoice.total": 564300})])

    def test_questions_change_nothing(self):
        check(self, [((QUOTE, "세액은 얼마고 합계는 얼마야?"), [number(36000), number(396000)], None),
                     ((QUOTE, "예산이 50만원인데 얼마 남아?"), [number(104000)], None)])

    def test_going_back_and_one_change_more(self):
        """12 x 30,000 less 20% is 288,000; with VAT 316,800."""
        check(self, [((QUOTE, "수량 40개로", "맨 처음 견적으로 돌려놓고 할인만 20% 적용"), [], {"invoice.qty": 12, "invoice.discount": 20, "invoice.total": 316800})])


class NoWrongValue(unittest.TestCase):
    def test_a_doubt_changes_nothing(self):
        check(self, [((QUOTE, "단가를 4만원으로 올릴까 말까"), [], None), ((QUOTE, "할인 15% 해줘야 하나"), [], None)])

    def test_a_part_of_the_units(self):
        """8 at 30,000 and 4 at 22,500 are 330,000; with VAT 363,000. Three free: 9 x 30,000 x 1.1."""
        check(self, [((QUOTE, "12개 중 4개만 25% 할인해줘"), [], {"invoice.qty": 12, "invoice.discount": 0, "invoice.total": 363000}),
                     ((QUOTE, "3개는 무료로 줘"), [], {"invoice.qty": 12, "invoice.total": 297000})])

    def test_more_of_a_discount_adds_to_it(self):
        self.assertNotEqual(Talk(self, QUOTE, "할인 10%", "할인 5% 더 해줘").values()["invoice.discount"], 5)


class QuoteLines(unittest.TestCase):
    def test_a_fee_and_what_it_does_with_vat(self):
        check(self, [((QUOTE, "설치비 5만원 넣어줘"), ["부가세"], {"invoice.install": 50000, "invoice.total": 446000}),
                     ((QUOTE, "설치비 5만원 넣어줘", "설치비 빼줘"), [], {"invoice.total": 396000})])

    def test_a_term_is_kept_and_not_computed_with(self):
        talk = Talk(self, QUOTE, "유효기간 45일 넣어줘")
        self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.total"]), (12, 396000))
        self.assertIn("45일", talk.say("유효기간이 며칠이지?"))


class SeveralThings(unittest.TestCase):
    def test_to_dos_finished_together(self):
        said = Talk(self, TODO).say("빨래 끝냈고 장보기도 다 했어. 뭐 남았어?")
        self.assertRegex(said, r"\d\. 청소")
        self.assertNotRegex(said, r"\d\. (?:빨래|장보기)")

    def test_a_schedule(self):
        check(self, [((PLAN, "제작이 2일 밀리면 언제 끝나?"), ["2027-03-12"], None),
                     ((PLAN, "제작이 2일 밀렸어"), [], {"list1.d2": 7, "list1.end": "2027-03-12"}),
                     ((PLAN, "설계를 이틀 늦게 시작해"), [], {"list1.start": "2027-03-03", "list1.d1": 2, "list1.end": "2027-03-12"})])

    def test_lists(self):
        check(self, [
            (("지출 목록: 점심 9000원, 버스 3000원", "간식 2500원이랑 책 15000원 추가"), [], {"list1.total": 29500}),
            (("재고: 컵 40개, 접시 25개", "컵이 접시보다 몇 개 많고 합치면 몇 개야?"), [number(15), number(65)], None)])
        self.assertRegex(Talk(self, "정산: 지수가 숙소 9만원, 현우가 기름 3만원 냈어").say("현우가 간식 2만원 더 냈어. 누가 얼마 보내?"), number(20000))


if __name__ == "__main__":
    unittest.main()
