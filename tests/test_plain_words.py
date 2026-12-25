"""Work said in everyday words: units, verbs and what an input is worked out from; a number nobody can place is asked about."""
import unittest

from goa.converted import service_years
from goa.settled import owners
from goa.specskill import spec_skills
from tests.spec_talk import Talk
import datetime


class Read(unittest.TestCase):
    def test_worked_out(self):
        for ask, cid, value in (
                ("BMI 92kg 188cm", "bmi.index", 26.0),
                ("주식 수익 계산: 7만원에 12주 사서 8만5천원에 팔았어", "stockprofit.profit", 180000),
                ("타일 계산: 가로 2m 세로 5m 바닥에 20cm 타일", "tiles.area", 10),
                ("전기요금 계산: 하루 7kWh씩 20일, 단가 200원", "electricity.charge", 28000),
                ("전기요금 계산: 하루 7kWh씩 20일, 단가 200원", "electricity.daily", 1400),   # over the 20 days said, not a month of 30
                ("퇴직금 계산: 연봉 3600만원, 근속 4년", "severance.pay", 3000000),
                ("서버 비용 계산: 서버 5대를 2년 쓰고 한 대에 월 4만원", "servercost.months", 24),
                ("채용 계획: 기획자 4명 마케터 3명, 연봉 4000만원", "hiring.headcount", 7),
                ("LTV 계산: 월 2만원 내고 평균 25개월 유지, 마진 50%", "ltv.churn", 4),
                ("감가상각 계산: 900만원 주고 산 복사기, 3년", "depreciation.cost", 9000000),
                ("Quote: 12 hours at 70000 won an hour", "invoice.total", 924000),
                ("독서 계획: 하루에 25쪽, 300쪽짜리 책", "reading.pages", 300)):
            with self.subTest(ask=ask):
                self.assertEqual(Talk(self, ask, lang="ko").values()[cid], value)

    def test_says_what_it_converted(self):
        talk = Talk(self)
        self.assertIn("3m × 6m로 넓이를 18㎡", talk.say("페인트 작업: 폭 3m 높이 6m 벽, 1회"))

    def test_shipping_is_added_after_the_tax(self):
        self.assertEqual(Talk(self, "견적서: 수량 10개, 단가 20000원, 배송비 4000원").values()["invoice.total"], 224000)

    def test_years_of_service_count_the_last_day(self):
        day = datetime.date
        self.assertEqual(service_years(day(2019, 5, 1), day(2023, 4, 30)), 4)
        self.assertEqual(service_years(day(2020, 1, 1), day(2020, 12, 31)), 1)

    def test_a_word_for_other_work_inside_a_value(self):
        own = owners(spec_skills("ko"), "구독 손익분기: 월 5000원, 서버비 월 200만원, 건당 원가 1000원")
        self.assertEqual([s.name for s in own], ["breakeven"])


class Asked(unittest.TestCase):
    def test_no_result_on_a_default_for_a_number_said(self):
        for ask in ("BMI 계산: 174 61", "관세 계산: 300달러짜리 물건, 관세율 10%", "견적서 써줘 40"):
            with self.subTest(ask=ask):
                talk = Talk(self)
                self.assertRegex(talk.say(ask), "인가요|알려 주")
                self.assertEqual(talk.values(), {})

    def test_yes_or_a_value_goes_on(self):
        for reply, weight in (("응", 58), ("63", 63), ("61kg이야", 61)):
            with self.subTest(reply=reply):
                talk = Talk(self)
                self.assertIn("58인가요?", talk.say("BMI 계산: 키 168 58"))
                talk.say(reply)
                self.assertEqual(talk.values()["bmi.weight"], weight)

    def test_a_number_no_input_can_take_is_only_told(self):
        talk = Talk(self)
        self.assertIn("쓰는 곳이 없어", talk.say("대출 상환 계산: 대출금 2억원, 금리 3%, 10년, 거치 2년"))
        self.assertEqual(talk.values()["loan.years"], 10)

    def test_the_calendar_works_out_no_meetings(self):
        self.assertNotIn("오후 2시", Talk(self).say("회의 4개면 몇 시에 끝나?"))


if __name__ == "__main__":
    unittest.main()
