"""What people say of a loan, a payslip, an event, spending, a schedule, stock and to-dos once there is one. Every expected
number was worked out by hand (or with a loan calculator) from the numbers in the message, not with GOA."""
import datetime
import tempfile
import unittest

from goa import workmore
from tests.spec_talk import Talk

LOAN = "대출 계산: 1억 2천만원, 10년, 연 6%"
PAY = "급여 계산: 기본급 360만원"
EVENT = "행사 준비: 50명, 예산 300만원"
SPENT = "지출: 저녁 24000원, 버스 3000원, 지하철 4500원"
PLAN = "일정: 설계 4일, 제작 6일, 검수 3일, 시작일 2027년 3월 1일"
STOCK = "재고: 컵 80개, 접시 35개"
TODO = "할 일: 장보기, 세탁소 가기, 화분 물주기"


class Asked(unittest.TestCase):
    """Worked out and said; nothing stored changes."""

    def same(self, first, ask, *parts):
        with self.subTest(ask=ask):
            talk = Talk(self, *first)
            before = talk.values()
            said = talk.say(ask)
            for part in parts:
                self.assertIn(part, said)
            self.assertEqual(talk.values(), before)

    def test_a_question(self):
        self.same([LOAN], "매달 200만원씩 갚으면 얼마나 걸려?", "72개월")          # log(1/0.7)/log(1.005) = 71.5
        self.same([LOAN], "매달 50만원씩 갚으면 몇 년 걸려?", "줄지 않습니다")       # 600,000 of interest a month
        self.same([PAY], "세금 떼기 전에는 얼마야?", "3,600,000")
        self.same([PAY], "이번 달은 15일만 일했어", "1,800,000")
        self.same([SPENT], "교통비는 모두 얼마야?", "7,500")
        self.same([SPENT], "하루 평균 얼마야? 7일치야", "4,500")
        self.same([SPENT], "제일 큰 거 빼면 얼마야?", "7,500")
        self.same([SPENT], "예산 9만원에서 몇 퍼센트 썼어?", "35%", "58,500")
        self.same(["견적서: 수량 8개, 단가 50000원", "할인 5%"], "할인 얼마나 해줬지?", "5%", "20,000")

    def test_kept_beside_the_result(self):
        for first, said, parts in (([LOAN], "원금균등으로 바꿔줘", ("1,600,000", "36,300,000")),     # 600,000 * 121 / 2
                                   ([LOAN], "거치기간 1년 넣어줘", ("600,000",)),
                                   ([PAY], "부양가족 3명이야", ("3명", "넣지 못했습니다")),
                                   ([EVENT], "50명 중에 4명은 채식이야", ("채식", "4명"))):
            with self.subTest(said=said):
                talk = Talk(self, *first)
                before = talk.values()
                text = talk.say(said)
                for part in parts:
                    self.assertIn(part, text)
                after = talk.values()
                self.assertEqual({k: after.get(k) for k in before}, before)
                self.assertEqual(len(after), len(before) + 1)


    def test_one_who_owes_less(self):
        """45,000 in all, 22,500 each: with 5,000 less Juno's share is 17,500, so Juno sends 2,500 and not 7,500."""
        for said in ("준호는 5천원 빼줘", "준호는 5000원만 덜 내게 해줘", "준호는 늦게 왔으니까 5000원 빼줘"):
            with self.subTest(said=said):
                talk = Talk(self, "정산: 지수가 저녁 3만원, 준호가 커피 만5천원 냈어")
                before = talk.values()
                text = talk.say(said)
                self.assertIn("준호 2,500 보냄", text)
                self.assertEqual({k: talk.values().get(k) for k in before}, before)


class Changed(unittest.TestCase):
    def value(self, first, said, key, value):
        with self.subTest(said=said):
            talk = Talk(self, *first)
            talk.say(said)
            self.assertEqual(talk.values().get(key), value)

    def test_a_change(self):
        self.value([EVENT], "3명 빼고 다 온대", "event.guests", 47)
        self.value([SPENT], "버스는 환불받았어", "list1.total", 28500)
        self.value([SPENT], "저녁값 절반은 지수가 냈어", "list1.total", 19500)
        self.value([SPENT], "저녁을 넷이 나눠 냈어", "list1.a1", 6000)
        self.value([STOCK], "컵 12개 팔았는데 5개 반품됐어", "list1.a1", 73)
        self.value([STOCK], "접시를 컵만큼으로 맞춰줘", "list1.a2", 80)

    def test_a_schedule(self):
        self.value([PLAN], "포장 2일을 설계랑 제작 사이에 넣어줘", "list1.items", "설계, 포장, 제작, 검수")
        self.value([PLAN], "검수를 제작 끝나기 이틀 전에 시작해", "list1.b3", "2027-03-08")          # made until the 10th
        self.value([PLAN], "검수를 3월 15일에 시작해줘", "list1.e3", "2027-03-17")
        self.value([PLAN], "설계가 하루 일찍 끝났어", "list1.d1", 3)

    def test_a_to_do(self):
        day = (datetime.date.today() + datetime.timedelta(1)).isoformat()
        talk = Talk(self, TODO, "세탁소 가기는 내일까지")
        self.assertIn(day, talk.values().values())
        said = talk.say("내일까지 할 일 뭐야?")
        self.assertIn("세탁소 가기", said)
        self.assertNotIn("장보기", said)
        talk.say("장보기는 안 해도 돼")
        self.assertNotIn("장보기", [v for k, v in talk.values().items() if "#" not in k])


class Left(unittest.TestCase):
    def test_nothing_to_read_without_the_work(self):
        talk = Talk(self)
        for text in ("택시는 환불받았어", "원금균등으로 바꿔줘", "교통비는 얼마야?", ""):
            self.assertFalse(workmore.reads(talk.agent, text), text)


if __name__ == "__main__":
    unittest.main()
