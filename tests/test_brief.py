"""Requests to show the result at the end of a message name nothing, and short sayings are read by what they point at."""
import re
import time
import unittest

from goa import brief, tails
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 40개, 단가 25000원"
PLAN = "일정: 설계 4일, 제작 9일, 검수 3일, 시작일 2027년 3월 1일"        # ends on 2027-03-16


class Case(unittest.TestCase):
    def values(self, *messages):
        return self.talk(*messages).values()

    def talk(self, *messages):
        return Talk(self, *messages, lang="ko" if re.search("[가-힣]", messages[0]) else "en")


class TailTest(Case):
    def test_the_change_before_it_is_kept(self):
        for text, want in (("하늘 빼고 새로 계산해줘", "하늘 빼줘"), ("물 1200원 추가해서 목록 보여줘", "물 1200원 추가해줘"), ("제작을 7일로 줄여서 다시 정리해줘", "제작을 7일로 줄여줘"),
                           ("탁자 빼고 합계 알려줘", "탁자 빼고 합계 얼마야?"), ("add tea 3000 won and show me the total", "add tea 3000 won"), ("drop the lamp, then redo it", "drop the lamp"),
                           ("redo it with 70 units", "change it to 70 units"), ("견적서: 탁자 3개 개당 9만원, 정리해줘", "견적서: 탁자 3개 개당 9만원")):
            with self.subTest(text=text):
                self.assertEqual(str(tails.cut(text)), want)

    def test_other_messages_stay_as_they_are(self):
        for text in ("다시 계산해줘", "할 일: 청소, 여름 휴일 정리해줘", "보고서를 요약해줘", "하늘 빼줘", "show me the list", "수량 30개로 바꾸고 단가는 9000원으로 해줘"):
            with self.subTest(text=text):
                self.assertEqual(str(tails.cut(text)), text)

    def test_it_is_no_item(self):
        split = "정산: 하늘 45000원, 바다 15000원, 구름 0원"
        self.assertEqual(self.values(split, "구름 빼고 다시 계산해줘")["list1.items"], "하늘, 바다")
        self.assertEqual(self.values(split, "노을도 추가해서 다시 나눠줘")["list1.items"], "하늘, 바다, 구름, 노을")
        got = self.values("견적서: 탁자 3개 개당 9만원, 스탠드 5개 개당 4만원 계산해줘")
        self.assertEqual((got["list1.items"], got["list1.total"]), ("탁자, 스탠드", 517000))
        self.assertIn("남은 할 일은 2개", self.talk("할 일: 청소, 빨래, 정리해줘").say("할 일 보여줘"))


class BriefTest(Case):
    def test_a_name_and_its_new_value(self):
        self.assertEqual(self.values("대출 계산: 2억, 20년, 연 5%", "기간 12년으로")["loan.years"], 12)
        self.assertEqual(self.values("퇴직금 계산: 월급 280만원, 근속 4년", "근속 7년 3개월로")["severance.years"], 7.25)
        self.assertEqual(self.values("적금 계산: 매달 20만원, 2년, 연 3%", "기간 4년으로")["deposits.months"], 48)

    def test_putting_back_undoes_the_change_right_before(self):
        self.assertEqual(self.values(QUOTE, "부가세 빼줘", "아니 다시 넣어줘")["invoice.vat"], 10)
        self.assertEqual(self.values(QUOTE, "부가세 빼줘", "수량 60개면?", "다시 넣어줘")["invoice.vat"], 0)

    def test_a_list_takes_several_of_one_thing_and_a_stage_in_its_place(self):
        self.assertEqual(self.values("지출: 간식 7000원, 버스 1500원", "우유 2500원 세 개")["list1.total"], 16000)
        self.assertEqual(self.values(PLAN, "도장 2일을 제작 앞에 넣어줘")["list1.items"], "설계, 도장, 제작, 검수")

    def test_the_most_that_keeps_a_total(self):
        got = self.values(QUOTE, "총액 200만원 안 넘는 선에서 수량 최대로 해줘")
        self.assertEqual((got["invoice.qty"], got["invoice.total"]), (72, 1980000))

    def test_small_sums_store_nothing(self):
        for first, ask, want in ((PLAN, "3월 13일까지 끝내려면 며칠 줄여야 해?", "3일"), ("적금 계산: 매달 100만원, 1년, 연 0%", "3천만원 모으려면 몇 년 걸려?", "30개월"),
                                 (QUOTE, "작년 단가 20000원이었는데 얼마나 올랐어?", "5,000(25%)"), (QUOTE, "무게가 개당 2kg이면 총 몇 kg이야?", "80kg"), (QUOTE, "연체료 4% 붙으면?", "1,144,000"),
                                 ("정산: 하늘 45000원, 바다 15000원", "다섯이서 나누면?", "12,000")):
            with self.subTest(ask=ask):
                talk = self.talk(first)
                before = talk.values()
                self.assertIn(want, talk.say(ask))
                self.assertEqual(talk.values(), before)

    def test_a_bonus_is_paid_once_a_year(self):
        self.assertIn("48,900,000", self.talk("Payslip: base pay 4000000", "add a bonus of 900000").say("what's my yearly pay?"))


class LongInputTest(unittest.TestCase):
    def test_long_repeated_text_is_read_fast(self):
        begun = time.process_time()
        for part in (" ", "빼고 ", "다시 계산해줘 ", "3년 6개월 ", "and redo it "):
            long = (part * 20000)[:20000]
            tails.cut(long)
            for pattern in (tails._TAIL_KO, tails._TAIL_EN, tails._JOINT, brief._MOST, brief._TO, brief._WAS):
                pattern.search(long)
        self.assertLess(time.process_time() - begun, 15)


if __name__ == "__main__":
    unittest.main()
