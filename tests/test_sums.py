"""Sums of daily life in one sentence. Every expected value is worked out by hand; nothing is stored."""
import unittest

from goa import sums
from tests.spec_talk import Talk

KO = (("김치찌개 9000원 2개랑 공기밥 1000원 3개 얼마야?", "21,000"), ("8만원짜리 2개 사면 25% 할인, 배송비 4000원이면 총 얼마야?", "124,000"), ("하루 우유 세 병 2000원씩 일주일이면 얼마야?", "42,000"),
      ("월세 45만원에 관리비 5만원이면 1년에 얼마야?", "6,000,000"), ("매달 15만원씩 모으면 100만원까지 몇 개월 걸려?", "7개월"), ("50분짜리 수업 6개면 총 몇 시간?", "5시간"),
      ("오후 2시 30분에 시작해서 105분이면 몇 시에 끝나?", "오후 4시 15분"), ("4명이서 하루 6시간씩 3일 일하면 총 몇 시간이야?", "72"), ("2배속으로 70분짜리 영상 보면 몇 분 걸려?", "35분"),
      ("작년 매출 800만원 올해 600만원이면 몇 퍼센트 줄었어?", "25%"), ("가격이 2만원에서 2만5천원으로 올랐으면 몇 퍼센트 올랐어?", "25%"), ("20만원의 10%를 세 번 연속 할인하면 얼마야?", "145,800"),
      ("2만원으로 1500원짜리 몇 개 사고 얼마 남아?", "13개"), ("5시간의 40%는 몇 시간이야?", "2시간"), ("5분의 2 더하기 3분의 1은?", "11/15"), ("2인분에 달걀 3개 필요하면 6인분은 몇 개야?", "9개"),
      ("유효기간은 2027-03-01부터 45일, 언제까지야?", "2027-04-15"))
EN = (("How much is 2 bagels at 3000 and 4 teas at 2500?", "16,000"), ("5 mugs at 12 dollars each with 10% off, how much?", "54"), ("My rent is 700 and internet is 50 a month, how much a year?", "9,000"),
      ("If I save 250 a month, how long until I have 2000?", "8 months"), ("A class starts at 13:20 and lasts 55 minutes, when does it end?", "14:15"), ("60 minutes at 1.5x speed is how long?", "40 minutes"),
      ("Sales went from 400 to 300, what percent change is that?", "25%"), ("What is 10% off 300 and then another 20% off?", "216"), ("How many weeks are there between 2027-05-03 and 2027-06-07?", "5 weeks"),
      ("A sauce needs 2 onions for 4 people, how many for 14?", "7"), ("Split 90 dollars between Kim and Lee, Lee pays twice as much", "Lee 60"), ("I work 6 hours a day for 4 days at 30 dollars an hour, how much do I earn?", "720"), ("What is 1/2 plus 2/5?", "9/10"))
NONE = ("의자 3개 12만원으로 바꿔줘", "단가 2만원으로 해줘", "수량 30개, 단가 5000원이면 합계 얼마야?", "make it 20 units at 5000", "회의 3개 잡아줘", "커피 3잔 15000원이야")


class Sums(unittest.TestCase):
    def test_values(self):
        for lang, rows in (("ko", KO), ("en", EN)):
            for text, value in rows:
                with self.subTest(text):
                    self.assertIn(value, sums.answer(text, lang) or "")

    def test_something_else(self):
        for text in NONE:
            with self.subTest(text):
                self.assertIsNone(sums.answer(text, "en" if text.isascii() else "ko"))

    def test_nothing_is_stored(self):
        talk = Talk(self, "견적서: 수량 12개, 단가 30000원")
        was = talk.values()
        self.assertIn("20%", talk.say("지난달 전기요금 5만원, 이번달 6만원이면 얼마나 올랐어?"))
        self.assertIn("3시간", talk.say("45분짜리 회의 4개면 총 몇 시간?"))
        self.assertEqual(talk.values(), was)


if __name__ == "__main__":
    unittest.main()
