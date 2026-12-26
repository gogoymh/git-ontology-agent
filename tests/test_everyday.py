"""Everyday sums asked in one sentence. Expected values are worked out by hand or known; today is fixed where it matters."""
import datetime
import time
import unittest
from unittest import mock

from goa import calculator, days, everyday, household, stats
from tests.spec_talk import Talk


def said(text, lang="ko"):
    return calculator.answer(text, lang) or stats.answer(text, lang) or everyday.answer(text, lang) or household.answer(text, lang)


KO = [
    ("90만원을 5:3:2로 나눠줘", "450,000원, 270,000원, 180,000원"), ("100원을 1:1:1로 나눠줘", "34원, 33원, 33원"),
    ("60에서 75가 되면 몇 % 늘어난 거야?", "25%"), ("80에서 60이 되면 몇 % 줄어든 거야?", "25%"),
    ("3시간 20분 빼기 50분은?", "2시간 30분"), ("1시간 40분 더하기 2시간 35분은?", "4시간 15분"),
    ("오전 8시 30분부터 오후 5시까지 몇 시간이야?", "8시간 30분"), ("밤 11시부터 다음 날 오전 7시까지 몇 시간이야?", "8시간입니다"),
    ("오전 10시부터 7시까지 몇 시간이야?", "9시간입니다. 끝나는 시각은 오후 7시"), ("9시부터 18시까지 점심 1시간 빼고 몇 시간?", "8시간입니다"),
    ("1유로 1500원일 때 30유로는 얼마야?", "45,000원"), ("배 4개에 6000원이면 10개는 얼마야?", "15,000원"), ("배 4개에 6000원이면 10000원으로 몇 개 살 수 있어?", "온전하게는 6개"),
    ("시속 90km로 225km 가면 몇 시간 걸려?", "2시간 30분"), ("150km를 2시간에 가면 시속 몇 km야?", "시속 75km"),
    ("반지름 3인 원의 넓이는?", "28.27"), ("밑변 9 높이 6인 삼각형의 넓이는?", "27입니다"), ("가로 6m 세로 5.5m 방은 몇 평이야?", "9.98평"), ("한 변이 7cm인 정사각형의 둘레는?", "28cm"),
    ("1부터 60까지 더하면?", "1,830"), ("1부터 9까지 홀수의 합은?", "25입니다"), ("84와 36의 최대공약수는?", "12입니다"), ("8과 12의 최소공배수는?", "24입니다"),
    ("29는 소수야?", "네, 29는 소수"), ("91은 소수야?", "7로 나누어떨어져"), ("84를 소인수분해해줘", "2^2 × 3 × 7"), ("28의 약수는?", "6개입니다: 1, 2, 4, 7, 14, 28"),
    ("6 팩토리얼은?", "720"), ("4!은?", "24입니다"), ("8명 중 3명을 뽑는 경우의 수는?", "56가지"), ("5명을 일렬로 세우는 경우의 수는?", "120가지"), ("6명 중에서 순서대로 2명을 뽑는 경우의 수는?", "30가지"),
    ("주사위 2개 던져서 합이 9일 확률은?", "1/9(11.11%)"), ("주사위 2개 던져서 합이 10 이상일 확률은?", "1/6(16.67%)"), ("주사위를 던져서 3이 나올 확률은?", "1/6"),
    ("동전 4번 던져서 모두 뒷면일 확률은?", "1/16(6.25%)"), ("동전 5번 던져서 앞면이 3번 나올 확률은?", "5/16"), ("동전 4번 던져서 적어도 1번 앞면이 나올 확률은?", "15/16"),
    ("4명이 10일 걸리는 일을 5명이 하면 며칠 걸려?", "8일 걸립니다"), ("매달 20만원씩 3년 모으면 얼마야?", "7,200,000원"), ("200을 2진수로 바꾸면?", "11001000"), ("이진수 1011을 10진수로 바꾸면?", "11입니다"),
    ("정가 8만원인데 6만원에 샀어. 할인율은?", "25%"), ("200000초는 며칠이야?", "2.31일"),
]
EN = [
    ("Split 900000 in a ratio of 5:3:1", "500,000, 300,000, 100,000"), ("How many hours from 10 pm to 6 am?", "8 hours"), ("How many ways to choose 2 out of 9?", "36 ways"),
    ("What is the LCM of 6 and 10?", "30"), ("What is the area of a circle with radius 3?", "28.27"), ("If 4 pears cost 6000 won, how much are 10?", "15,000"),
    ("What is the probability of rolling a sum of 9 with two dice?", "1/9"), ("Is 97 a prime number?", "Yes"), ("If 2 workers take 9 days, how long would 3 take?", "6 days"),
]
# nothing here says a whole sum: work that is open must get these, or nobody
LEFT_ALONE = ["단가를 3:2로 바꿔줘", "3명 추가해줘", "2개 더 사줘", "소수점은 버려줘", "주사위 그림 그려줘", "비율이 궁금해", "Change it to 9 am", "다음 주 회의 몇 시야?", "수량 3개에 단가 1000원으로 바꿔줘", "100명 행사 준비해줘"]


class Sums(unittest.TestCase):
    def test_answers(self):
        for rows, lang in ((KO, "ko"), (EN, "en")):
            for text, needle in rows:
                with self.subTest(text=text):
                    self.assertIn(needle, said(text, lang) or "")

    def test_only_a_whole_sentence_is_one(self):
        for text in LEFT_ALONE:
            with self.subTest(text=text):
                self.assertIsNone(everyday.answer(text, "en" if text.isascii() else "ko"))

    def test_large_numbers_are_refused_not_worked_out(self):
        for text in ("5000 팩토리얼은?", "주사위 100000개 던져서 합이 7일 확률은?", "9999999999999999는 소수야?", "99999명 중 5000명을 뽑는 경우의 수는?", "동전 99999번 던져서 모두 앞면일 확률은?"):
            with self.subTest(text=text):
                start = time.process_time()
                self.assertIn("너무 커서", everyday.answer(text, "ko") or "")
                self.assertLess(time.process_time() - start, 0.5)

    def test_every_reader_is_quick_on_repeated_pieces(self):
        """At most MAX_CHARS characters reach them: a pattern that tries every way to share them out would hang there."""
        for piece in ("1만 ", "1,111,", "2시간 30분 ", "1 and ", "12, ", "오전 9시 ", "1:", "사과 ", "1명 중 ", "1과 ", "가로 1 ", "월 5만원에 ", "하루 2잔 ", "월세 5만원, ", "직원 2명 ", "보험 3% ", "4m x 3m ", "3학점 A+ "):
            for frame in ("{}", "{}의 평균은?", "오전 9시부터 {}까지 몇 시간", "주사위 {}확률은?"):
                text = frame.replace("{}", piece * ((190 - len(frame)) // len(piece)))
                with self.subTest(text=text[:40]):
                    start = time.process_time()
                    said(text)
                    self.assertLess(time.process_time() - start, 0.5)


class Fixed(datetime.date):
    @classmethod
    def today(cls):
        return cls(2027, 3, 31)       # a Wednesday, the last day of its month


class Calendar(unittest.TestCase):
    def test_days_said_in_words(self):
        with mock.patch.object(datetime, "date", Fixed):
            for text, needle in (("어린이날까지 며칠 남았어?", "35일 남았습니다"), ("다음 주 화요일은 며칠이야?", "2027-04-06"), ("이번 주 일요일이 며칠이야?", "2027-04-04"),
                                 ("이번 달 말일이 언제야?", "2027-03-31"), ("다음 달 말일은 언제야?", "2027-04-30"), ("2주 뒤 금요일은 며칠이야?", "2027-04-16"), ("1개월 뒤는 며칠이야?", "2027-04-30"),
                                 ("2027-04-10까지 며칠 남았어?", "10일 남았습니다"), ("내일 무슨 요일이야?", "목요일"), ("크리스마스는 무슨 요일이야?", "토요일"), ("추석까지 며칠 남았어?", "해마다 날짜가 달라서")):
                with self.subTest(text=text):
                    self.assertIn(needle, said(text) or "")
            self.assertIn("2027-04-09, a Friday", said("What date is next Friday?", "en") or "")

    def test_written_as_dates(self):
        today = datetime.date(2028, 1, 31)     # a Monday
        for text, out in (("다음 주 월요일부터", "2028-02-07부터"), ("다다음 주 금요일", "2028-02-18"), ("다음 달 말일", "2028-02-29"), ("다음 달 5일", "2028-02-05"), ("next Friday", "2028-02-11"), ("다음 주는 바빠", "다음 주는 바빠")):
            with self.subTest(text=text):
                self.assertEqual(days.iso(text, today), out)


class InATalk(unittest.TestCase):
    def test_nothing_is_stored_and_open_work_goes_on(self):
        talk = Talk(self, "견적서: 수량 8개, 단가 25000원")
        head, before = talk.head(), talk.values()
        for text, needle in (("9명 중 2명을 뽑는 경우의 수는?", "36가지"), ("90만원을 5:3:2로 나눠줘", "450,000"), ("1유로 1500원일 때 30유로는 얼마야?", "45,000")):
            with self.subTest(text=text):
                self.assertIn(needle, talk.say(text))
        self.assertEqual((talk.head(), talk.values()), (head, before))


if __name__ == "__main__":
    unittest.main()
