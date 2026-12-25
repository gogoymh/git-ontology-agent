"""Sums of everyday life answered at once, and none of them stored (GOA-35)."""
import datetime
import time
import unittest
from unittest import mock as um

from goa import calculator, clock, instant
from tests.say_and_check import check, number
from tests.spec_talk import Talk


def ko(text):
    return calculator.answer(text, "ko") or instant.answer(text, "ko") or ""


def en(text):
    return calculator.answer(text, "en") or instant.answer(text, "en") or ""


class Answers(unittest.TestCase):
    def each(self, ask, rows):
        for text, needle in rows:
            with self.subTest(text=text):
                self.assertRegex(ask(text), needle)

    def test_prices(self):
        self.each(ko, [("부가세 별도 7만원짜리 2개면 얼마야?", number(154000)), ("부가세 포함 7만원짜리 2개면 얼마야?", number(140000)),
                       ("6천원에 사서 만원에 팔면 마진율은?", r"40%.*4,000원"), ("원가 만원, 판매가 8천원이면 마진율은?", r"-25%.*손해"),
                       ("20% 할인에 추가 25% 할인이면 총 몇 % 할인이야?", "40%"), ("정가 9만원에서 20% 할인하면 얼마야?", number(72000)),
                       ("200만원에서 3.3% 떼면 얼마야?", number(1934000)), ("250유로를 환율 1500원으로 바꾸면?", number(375000)),
                       ("환율 900원일 때 5000엔은 얼마야?", r"45,000원.*100엔")])   # the yen is quoted for a hundred

    def test_pay_and_interest(self):
        self.each(ko, [("월 310만원 벌면 연봉 얼마야?", number(37200000)), ("연봉 4000만원에서 4300만원이 되면 인상률은?", r"7\.5%"),
                       ("연 8% 복리로 500만원이 1000만원 되려면 몇 년 걸려?", r"약 9년"), ("200만원을 연 4% 단리로 2년 맡기면 얼마야?", number(2160000)),
                       ("900만원을 6개월로 나누면 월 얼마야?", number(1500000)), ("60점, 80점인데 평균 75점이 되려면 다음 시험은 몇 점이어야 해?", "85점")])

    def test_equations(self):
        self.each(ko, [("x + 8 = 21 풀어줘", r"x = 13입"), ("4x - 1 = 11이면 x는?", r"x = 3입"), ("2x + 6 = 4x 풀어줘", r"x = 3입"), ("3y = 7 풀어줘", r"y = 7/3"), ("x^2 - 7x + 10 = 0 풀어줘", r"= 2 .*= 5"),
                       ("x^2 + 1 = 0 풀어줘", "실수 해가 없"), ("x + 1 = x + 1 풀어줘", "어떤 수"), ("x^3 = 27 풀어줘", "이차 이하"), ("1/x = 2 풀어줘", "이차 이하"), ("합이 30이고 차가 8인 두 수는?", "19, 11")])
        self.each(en, [("Solve 5x - 5 = 20", "x = 5"), ("Solve 2(x + 3) = 4x", r"x = 3\."), ("What is x if 2x + 6 = 4x", r"x = 3\.")])
        for text in ("x = 3", "이익 = 매출 - 원가", "a = b + 1 풀어줘"):   # a value, a formula, two unknowns
            self.assertNotRegex(ko(text), r"= \d+입")

    def test_numbers_written_another_way(self):
        self.each(ko, [("0.375를 분수로 바꾸면?", "3/8"), ("2/3 더하기 1/4은 분수로 얼마야?", "11/12"), ("2시간 5분은 몇 초야?", number(7500)), ("시속 90km는 초속 몇 m야?", "초속 25m"),
                       ("1994를 로마 숫자로 바꾸면?", "MCMXCIV"), ("cos 60도는?", r"0\.5"), ("tan 90도는?", "정의되지"), ("log10(100000)은?", r"(?<!\d)5입"), ("47만원을 한글로 써줘", "사십칠만"),
                       ("'가나다 라마' 글자 수 세줘", "6자.*5자"), ("33제곱미터는 몇 평이야?", r"9\.98")])
        self.each(en, [("What is 0.375 as a fraction?", "3/8"), ("What is the margin if I buy at 6000 and sell at 10000?", "40%")])


class Days(unittest.TestCase):
    TODAY = datetime.date(2030, 6, 15)

    def setUp(self):
        class Fixed(datetime.date):
            @classmethod
            def today(cls):
                return cls(2030, 6, 15)
        p = um.patch.object(instant.datetime, "date", Fixed)
        p.start()
        self.addCleanup(p.stop)

    def test_ages_leap_days_and_weeks(self):
        for text, needle in (("1988-06-15에 태어났으면 만 몇 살이야?", "42세"), ("1988-06-16에 태어났으면 만 몇 살이야?", "41세"), ("2월 29일은 언제 또 와?", "2032년"),
                             ("2100년은 윤년이야?", "아닙"), ("2027-01-01은 몇 번째 주야?", "2026년의 53번째")):
            with self.subTest(text=text):
                self.assertRegex(ko(text), needle)
        self.assertRegex(en("How old is someone born on June 16, 1988?"), "41")


class Elsewhere(unittest.TestCase):
    def test_summer_and_winter(self):
        for ask, text, needle in (
                (ko, "2027년 1월 15일 오후 3시는 뉴욕 시간으로 몇 시야?", "1월 15일 오전 1시"), (ko, "2027년 7월 15일 오후 3시는 뉴욕 시간으로 몇 시야?", "7월 15일 오전 2시"),
                (ko, "2027년 1월 15일 한국 시간 오전 9시는 런던 몇 시야?", "오전 12시"), (ko, "2027년 7월 15일 한국 시간 오전 9시는 런던 몇 시야?", "오전 1시"),
                (en, "What time is it in Tokyo when it is 9 pm in Paris on 2027-07-15?", "4:00 AM on 2027-07-16"),
                (ko, "2027년 7월 15일 오후 3시는 미국 시간으로 몇 시야?", "여러 개"),
                (ko, "2027년 3월 14일 뉴욕 시간 오전 2시 30분은 한국 몇 시야?", "건너뛴")):
            with self.subTest(text=text):
                self.assertRegex(ask(text), needle)

    def test_without_time_zone_data(self):
        """Windows has none: that is said, and no hour is made up."""
        import zoneinfo
        with um.patch.object(zoneinfo, "ZoneInfo", side_effect=zoneinfo.ZoneInfoNotFoundError("none")), self.assertLogs("goa.clock", "WARNING"):
            said = ko("2027년 1월 15일 오후 3시는 뉴욕 시간으로 몇 시야?")
        self.assertIn("시간대 자료가 없어", said)
        self.assertNotRegex(said, r"\d시")


class InAConversation(unittest.TestCase):
    QUOTE = "견적서: 수량 8개, 단가 25000원"

    def test_nothing_is_stored(self):
        check(self, [((self.QUOTE, "부가세 별도 7만원짜리 2개면 얼마야?"), [number(154000)], None), ((self.QUOTE, "4x - 1 = 11이면 x는?"), ["x = 3"], None),
                     ((self.QUOTE, "250달러를 환율 1400원으로 바꾸면?"), [number(350000)], None),
                     (("급여 계산: 기본급 300만원", "월급 410만원이면 연봉은 얼마야?"), [number(49200000)], None)])

    def test_a_change_is_still_a_change(self):
        self.assertEqual(Talk(self, self.QUOTE, "단가를 만원으로 바꿔줘").values()["invoice.price"], 10000)


class LongInput(unittest.TestCase):
    PIECES = (" ", "3", "1,", "가", "x", "x+", "(", "3 ", "80점, ", "1시간 ", "할인 ", "10% ", "i", "뉴욕 ", "1/2 ", "2027-01-04 ", "'")
    FRAMES = ("{}", "원가 {}원에 팔면 마진율은?", "x{} = 3 풀어줘", "부가세 별도 {}개면 얼마야?", "30% 할인{}추가 10% 할인이면?", "평균 {}점이 되려면 몇 점이어야 해?", "'{}' 글자 수 세줘", "오후 3시는 {} 몇 시야?", "연 5% 복리로 {} 되려면 몇 년 걸려?", "solve {} = 0", "{} as a fraction")

    def test_no_input_hangs(self):
        slow = []
        for size in (190, 2000, 20000):
            for frame in self.FRAMES:
                for piece in self.PIECES:
                    text = frame.replace("{}", piece * (max(1, size - len(frame)) // len(piece)))[:size + 40]
                    start = time.process_time()
                    instant.answer(text, "ko")
                    spent = time.process_time() - start
                    if spent > 3:
                        slow.append((size, frame, piece, round(spent, 1)))
        self.assertEqual(slow, [])


if __name__ == "__main__":
    unittest.main()
