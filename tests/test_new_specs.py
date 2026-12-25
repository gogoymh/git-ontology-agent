"""The sixteen kinds of work of GOA-34: their results, worked out by hand, before a correction, after it and after an undo.

What every spec must do (examples, what-ifs, why, recomputing no more than needed) is covered by the modules that read
goa/specs."""
import re
import unittest

from tests.spec_talk import Talk

ROWS = [
    ("손익계산: 매출 4000만원, 매출원가 2500만원, 판관비 700만원", {"profit.operating": 8000000, "profit.operating_rate": 20}, "판관비를 900만원으로 바꿔줘", {"profit.operating": 6000000, "profit.operating_rate": 15}),
    ("감가상각 계산: 취득가 2600만원, 내용연수 6년, 잔존가치 200만원", {"depreciation.yearly": 4000000}, "내용연수를 8년으로 바꿔줘", {"depreciation.yearly": 3000000}),
    ("ROI 계산: 투자 400만원, 회수 500만원", {"roi.rate": 25, "roi.gain": 1000000}, "회수를 700만원으로 바꿔줘", {"roi.rate": 75}),
    ("판매가 계산: 원가 6000원, 마진율 25%", {"pricing.price": 8000, "pricing.profit": 2000}, "마진율을 40%로 바꿔줘", {"pricing.price": 10000}),
    ("BMI 계산: 키 160cm, 몸무게 64kg", {"bmi.index": 25}, "몸무게를 51.2kg으로 바꿔줘", {"bmi.index": 20}),
    ("연비 계산: 주행 거리 360km, 주유량 30리터, 리터당 1500원", {"fuel.per_liter": 12, "fuel.cost": 45000}, "주유량을 45리터로 바꿔줘", {"fuel.per_liter": 8, "fuel.cost": 67500}),
    # 5,000,000/1.1 + 5,000,000/1.21 = 4,545,454.5 + 4,132,231.4 = 8,677,686
    ("NPV 계산: 초기 투자 800만원, 매년 500만원, 2년, 할인율 10%", {"npv.value": 677686}, "초기 투자를 900만원으로 바꿔줘", {"npv.value": -322314}),
    # interest 200,000 x 6% / 12 x (10 x 11 / 2) = 55,000; tax 8,470
    ("적금 계산: 매달 20만원, 연 6%, 10개월", {"deposits.gross": 2055000, "deposits.net": 2046530}, "매달 넣는 금액을 40만원으로 바꿔줘", {"deposits.gross": 4110000}),
    ("LTV 계산: 월 매출 2만원, 마진율 60%, 이탈률 4%", {"ltv.value": 300000}, "이탈률을 6%로 바꿔줘", {"ltv.value": 200000}),
    ("전월세 전환 계산: 보증금 2억원, 전환율 4.5%", {"jeonse.monthly": 750000}, "전환율을 6%로 바꿔줘", {"jeonse.monthly": 1000000}),
    ("회의 비용 계산: 참석자 6명, 3시간, 시급 2만원", {"meetingcost.total": 360000}, "참석자를 4명으로 바꿔줘", {"meetingcost.total": 240000}),
    ("프리랜서 원천징수 계산: 지급액 300만원", {"withholding.withheld": 99000, "withholding.net": 2901000}, "지급액을 50만원으로 바꿔줘", {"withholding.withheld": 16500, "withholding.net": 483500}),
    # with a 12% yearly fee over 5 months: 900,000 x 1% x (5 + 1) / 2 = 27,000
    ("할부 계산: 구매 금액 90만원, 6개월", {"installment.monthly": 150000}, "5개월로 바꿔줘", {"installment.monthly": 180000}),
    ("할부 계산: 구매 금액 90만원, 5개월, 수수료율 12%", {"installment.fee": 27000, "installment.monthly": 185400}, "수수료율을 0%로 바꿔줘", {"installment.monthly": 180000}),
    ("전환율 계산: 방문자 2500명, 구매 75명", {"conversion.rate": 3}, "구매를 100명으로 바꿔줘", {"conversion.rate": 4}),
    ("이동 시간 계산: 거리 135km, 시속 90km", {"traveltime.hours": 1.5}, "거리를 225km로 바꿔줘", {"traveltime.hours": 2.5}),
    ("투입 인력 계산: 작업량 90시간, 하루 6시간, 5명", {"staffing.days": 3}, "인원을 2명으로 바꿔줘", {"staffing.days": 8}),   # 90 / 12 = 7.5
]


class NewWork(unittest.TestCase):
    def test_result_correction_and_undo(self):
        for ask, first, change, second in ROWS:
            with self.subTest(ask=ask):
                talk = Talk(self, ask)
                before = talk.values()
                self.assertEqual({k: before.get(k) for k in first}, first)
                talk.say(change)
                after = talk.values()
                self.assertEqual({k: after.get(k) for k in second}, second)
                self.assertEqual(len([k for k in after if "#" not in k]), len([k for k in before if "#" not in k]))
                talk.say("되돌려줘")
                back = talk.values()
                self.assertEqual({k: back.get(k) for k in before if "#" not in k}, {k: v for k, v in before.items() if "#" not in k})

    def test_what_is_assumed_is_said(self):
        for ask, needle in (("적금 계산: 매달 20만원, 연 6%, 10개월", r"단리.*15\.4%"), ("프리랜서 원천징수 계산: 지급액 300만원", r"3\.3%")):
            with self.subTest(ask=ask):
                self.assertTrue(re.search(needle, Talk(self).say(ask)))

    def test_words_of_other_work(self):
        """A meeting is still looked up, a wage beside a payslip is its base pay, and operating expenses are no expense report."""
        self.assertIn("오후 2시", Talk(self).say("내일 회의 언제야?"))
        both = Talk(self, "회의 비용 계산: 참석자 3명, 2시간, 시급 1만원. 그리고 급여 계산: 기본급 300만원").values()
        self.assertEqual((both["meetingcost.total"], both["payroll.base"]), (60000, 3000000))
        en = Talk(self, "Profit and loss: revenue 5000000, cost of goods 2000000, operating expenses 1000000", lang="en").values()
        self.assertEqual(en["profit.operating"], 2000000)
        self.assertFalse([k for k in en if k.startswith("expense.")])


if __name__ == "__main__":
    unittest.main()
