"""Sums of everyday life in one sentence (goa.daily): each answer was worked out by hand here."""
import datetime
import time
import unittest

from goa import daily


def said(text, lang=""):
    return daily.answer(text, lang or ("en" if text.isascii() else "ko"))


class Sums(unittest.TestCase):
    CASES = (
        ("가형은 월 3만원에 설치비 6만원, 나형은 월 5만원에 설치비 없음. 6개월 쓰면 어느 게 싸?", "가형이 60,000원 쌉니다"),      # 24만 / 30만
        ("가형은 월 3만원에 설치비 6만원, 나형은 월 5만원에 설치비 없음. 몇 달부터 가형이 유리해?", "4개월부터"),                # both 15만 at 3
        ("Plan X is 20 dollars a month plus 90 dollars to join, plan Y is 35 dollars a month with no fee. Which is cheaper over 6 months?", "cost the same: "),
        ("우유 한 개 2700원, 하루 3개, 한 달 20일이면 얼마야?", "162,000원"), ("Tea is 3000 won, 3 cups a day, 20 days a month. How much is that?", "180,000 won"),
        ("시급 11000원에 하루 5시간 주 3일 일하면 한 달에 얼마야?", "716,925원"), ("시급 11000원에 하루 5시간 주 3일 일하면 일주일에 얼마야?", "165,000원"),   # 165,000 × 4.345
        ("월 이용료 14900원, 2년이면 얼마야?", "357,600원"), ("하루 7000보 걸으면 일주일에 몇 보야?", "49,000보"), ("하루 30분 운동하면 한 달에 몇 분이야?", "900분"),
        ("8만원짜리를 25% 할인받고 쿠폰 7000원 쓰면 얼마야?", "53,000원"), ("80000 won with 25% off and a 7000 won coupon", "53,000 won"),
        ("300ml 1200원, 1.5L 4500원 중에 어느 게 더 싸?", "1.5L이 더 쌉니다. 100ml에 300원"), ("2kg 9000원이랑 500g 2500원 중 뭐가 이득이야?", "더 쌉니다. 100g에 450원"),
        ("3장 6000원, 5장 10000원 중에 뭐가 싸?", "같습니다"), ("Which is cheaper: 3 pieces for 6000 won or 8 pieces for 12000 won?", "8 pieces is cheaper: 1,500 won each"),
        ("매출 2억이 매년 10%씩 늘면 2년 뒤 얼마야?", "242,000,000"), ("회원 1000명이", None), ("1억에서 매년 10%씩 줄면 2년 뒤 얼마야?", "81,000,000"),
        ("Save 100 dollars every month for 2 years at 0%", "2,400 dollars"),
        ("10시에 시작해서 50분짜리 3개 연속으로 하면 몇 시에 끝나?", "12시 30분"), ("수업 40분짜리 4개 연속으로 하면 오후 2시에 시작해서 몇 시에 끝나?", "오후 4시 40분"),
        ("영화 2시간짜리 2편 연속으로 보면 밤 10시에 시작해서 몇 시에 끝나?", "다음 날 오전 2시"),
        ("2027년 1월 4일부터 1월 15일까지 평일만 며칠이야?", "평일은 10일"), ("2027년 1월 4일부터 1월 15일까지 주말은 며칠이야?", "주말은 2일"),
    )

    def test_answers(self):
        for text, needle in self.CASES:
            with self.subTest(text=text):
                if needle is None:
                    self.assertIsNone(said(text))
                else:
                    self.assertIn(needle, said(text) or "")

    def test_when_a_book_is_finished(self):
        today = datetime.date.today()
        for text, days in (("오늘부터 하루 25쪽씩 110쪽 책 읽으면 언제 끝나?", 4), ("내일부터 하루 3강씩 12강 들으면 언제 끝나?", 4), ("If I read 40 pages a day, when will I finish a 200 page book?", 4)):
            with self.subTest(text=text):
                self.assertIn((today + datetime.timedelta(days=days)).isoformat(), said(text) or "")

    def test_what_was_assumed_is_said(self):
        self.assertIn("4.345주", said("시급 11000원에 하루 5시간 주 3일 일하면 한 달에 얼마야?"))
        self.assertIn("주휴수당", said("시급 11000원에 하루 5시간 주 3일 일하면 한 달에 얼마야?"))
        self.assertIn("30일로", said("하루 9000보 걸으면 한 달에 몇 보야?"))

    def test_other_sentences_are_left_alone(self):
        for text in ("견적서: 수량 8개, 단가 25000원", "단가를 월 3만원으로 바꿔줘", "수량 12개면 얼마야?", "하루에 2개씩 팔려", "할인 20% 넣어줘", "3개월 할부로 해줘", "월 5만원이야",
                     "500ml 1500원, 2kg 4800원 중에 뭐가 더 싸?", "시급 12000원으로 급여 계산해줘", "내일 9시에 회의 잡아줘", "쿠폰 5000원 추가해줘"):
            with self.subTest(text=text):
                self.assertIsNone(said(text))

    def test_every_reader_is_quick_on_repeated_pieces(self):
        for piece in ("1만 ", "월 5만원에 ", "가입비 1만원, ", "2개 3000원, ", "하루 2잔 ", "30% 할인 ", "1시간 30분 ", "a 10 ", "가 ", "3개월 ", "매년 1% ", "평일 ", "1,"):
            for frame in ("{}", "{}뭐가 싸?", "{}이면 얼마야?", "하루 {}언제 끝나?", "시급 {}일하면 한 달에 얼마야?", "save {}a month"):
                text = frame.replace("{}", piece * ((190 - len(frame)) // len(piece)))
                with self.subTest(text=text[:40]):
                    start = time.process_time()
                    said(text)
                    self.assertLess(time.process_time() - start, 0.5)


if __name__ == "__main__":
    unittest.main()
