"""Conditions on one item, days off and order (goa.terms), and everyday wording that once stored a wrong value."""
import time
import unittest

from goa import phrased, terms
from tests.say_and_check import check, number
from tests.spec_talk import Talk

ITEMS = "견적서: 램프 3개 개당 4만원, 선반 2개 개당 9만원"                     # 120,000 + 180,000, 330,000 with VAT
PLAN = "일정 짜줘: 조사 2일, 구축 4일, 검수 1일, 시작일 2027-03-01, 주말 제외"     # Mon 1st; ends Tue 9th


class OneItem(unittest.TestCase):
    def test_terms(self):
        check(self, [((ITEMS, "선반만 20% 할인해줘"), [number(290400)], {"list1.total": 290400}), ((ITEMS, "선반에는 할인 20% 적용해줘"), [], {"list1.total": 290400}),
                     ((ITEMS, "램프는 10%, 선반은 20% 할인해줘"), [], {"list1.total": 277200}), ((ITEMS, "선반만 20% 할인해줘", "선반 할인은 취소해줘"), [], {"list1.total": 330000}),
                     ((ITEMS, "램프 하나는 무료로 줄게"), [], {"list1.total": 286000}), ((ITEMS, "모든 품목 수량을 두 배로"), [], {"list1.q1": 6, "list1.q2": 4, "list1.total": 660000}),
                     ((ITEMS, "선반은 부가세 빼줘"), [], {"list1.total": 312000}), ((ITEMS, "램프 단가를 5천원 낮춰줘"), [], {"list1.total": 313500})])

    def test_days_off(self):
        check(self, [((PLAN, "3월 3일은 휴일이야"), ["2027-03-10"], {"list1.end": "2027-03-10"}), ((PLAN, "구축이랑 검수 순서 바꿔줘"), [], {"list1.items": "조사, 검수, 구축"})])


class NoWrongValue(unittest.TestCase):
    def test_everyday_wording(self):
        check(self, [(("월 20만원씩 2년 저축하면 얼마야?",), [r"4,8\d\d,\d{3}|4,9\d\d,\d{3}"], {}),
                     (("급여 계산: 기본급 200만원", "세전이랑 세후 차이가 얼마야?"), [number(60000)], None),
                     (("매출 4월 200만원, 5월 300만원, 6월 270만원", "전월 대비 증감률 보여줘"), [r"50 ?%", r"-10 ?%"], None),
                     (("태블릿 A는 60만원에 0.5kg, B는 45만원에 0.7kg", "더 가벼운 건?"), ["A"], None), (("태블릿 A는 60만원에 0.5kg, B는 45만원에 0.7kg", "가격 차이는?"), [number(150000)], None)])

    def test_a_bill_shared(self):
        said = Talk(self).say("지수가 점심 9만원, 현우가 커피 3만원 냈고 수아까지 셋이 똑같이 나눌 거야. 누가 누구한테 얼마 줘야 해?")    # 40,000 each
        self.assertRegex(said, r"수아 → 지수 40,000원")
        self.assertRegex(said, r"현우 → 지수 10,000원")


class Quick(unittest.TestCase):
    def test_repeated_pieces(self):
        talk = Talk(self, ITEMS)
        jobs = talk.agent._jobs()
        for piece in ("램프 ", "램프 10%, ", "할인 ", "민수가 1만원, ", "1월 3만원, ", "A는 1만원에 1kg, ", "월 5만원씩 ", "하나는 무료 "):
            for size in (190, 20000):
                text = piece * (size // len(piece)) + "할인해줘"
                with self.subTest(piece=piece, size=size):
                    start = time.process_time()
                    terms.answer(talk.agent, text, 9, jobs)
                    phrased.full(talk.agent, text)
                    self.assertLess(time.process_time() - start, 3)


if __name__ == "__main__":
    unittest.main()
