"""Words that were read as something else, and long messages: what is not said is never made up, and nothing hangs."""
import time
import unittest

from tests.say_and_check import number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"       # 220,000 with VAT


class Amounts(unittest.TestCase):
    def test_spoken_amounts(self):
        for said, price in (("만 삼천 오백원", 13500), ("이만 육천원", 26000), ("1만 7천 5백원", 17500), ("사만 천 이백원", 41200)):
            with self.subTest(said=said):
                self.assertEqual(Talk(self, QUOTE, f"단가를 {said}으로 바꿔줘").values()["invoice.price"], price)

    def test_answers(self):
        for text, needle in (("합계를 달러로 바꾸면? 환율 1375원", number(160)), ("합계를 4명이 나누면 1인당 얼마야?", number(55000)), ("계약금 20%는 얼마야?", number(44000)),
                             ("합계가 30만원 넘어?", number(220000)), ("수량을 늘려줘", "몇|얼마")):
            with self.subTest(text=text):
                talk = Talk(self, QUOTE)
                before = talk.values()
                self.assertRegex(talk.say(text), needle)
                self.assertEqual(talk.values(), before)

    def test_a_rate_is_no_price(self):
        values = Talk(self, "환율 1375원, 200달러 견적서 만들어줘").values()
        self.assertNotIn(1375, values.values())

    def test_typos(self):
        self.assertEqual(Talk(self, "견젹서: 수랑 8개, 단까 25000원").values().get("invoice.total"), 220000)

    def test_an_amount_too_large_for_a_float_is_no_crash(self):
        for text in ("환율 1380원, " + "9" * 400 + "달러 견적서", "급여 계산: 시급 " + "9" * 400 + "원"):
            with self.subTest(text=text[:12]):
                self.assertTrue(Talk(self).say(text))

    def test_a_city_the_demo_has_nothing_for(self):
        for text, city in (("속초 여행 계획 짜줘 2박 3일", "속초"), ("목포 출장 계획 짜줘", "목포")):
            with self.subTest(text=text):
                talk = Talk(self)
                said = talk.say(text)
                self.assertIn(city, said)
                self.assertNotIn("부산", said + str(talk.values()))


class LongMessages(unittest.TestCase):
    """CPU time, so that a busy machine fails nothing; the bound is the three seconds a user would wait."""

    PIECES = {"blank": " ", "tab": "\t", "line": "\n", "comma": ",", "digit": "3", "sentence": "수량을 12개로 바꿔줘 ", "date": "2027-01-04 ", "step": "거기서 3만원 빼면 ", "point": "두 번째 요청 때로 ",
              "both": "수량은 3개로 하고 ", "check": "총액이 3만원 맞아 ", "span": "10부터 50까지 ", "paid": "내가 3만원 냈고 ", "with": "민지랑 ",
              "asks": "총액이 3만원 넘는지 알려주고 ", "part": "12개 중 3개만 ", "fee": "설치비 3만원 넣고 ", "city": "대구 출장도 ", "slip": "제작이 2일 밀리면 ", "did": "빨래랑 ",
              "waits": "고객이 승인하면 ", "but": "의자 빼고 ", "tier": "50개 이상이면 5%, ", "sold": "컵 9개 팔았는데 ",
              "refund": "택시 환불받았고 ", "worth": "환율 얼마야 ", "of": "견적 총액의 ", "again": "새로 하나 더 ", "back": "최근 정정 2개 ", "show": "견적서 다시 보여 "}
    FRAMES = ("수량을{}12개로 바꿔줘", "만약{}수량이 12개면?", "1부터{}60까지 더하면?")

    def longest(self, size, opening):
        slow, opened = [], Talk(self, opening).packed()
        for name, piece in self.PIECES.items():
            for frame in self.FRAMES:
                talk = opened.again(self)
                text = frame.replace("{}", piece * (size // len(piece)))
                start = time.process_time()
                talk.say(text)
                spent = time.process_time() - start
                if spent > 3:
                    slow.append((name, frame, round(spent, 1)))
        return slow

    def test_two_thousand_characters(self):
        self.assertEqual(self.longest(2000, QUOTE), [])

    def test_twenty_thousand_characters(self):
        self.assertEqual(self.longest(20000, QUOTE), [])

    def test_while_the_work_still_runs(self):
        slow = []
        for piece in ("i got the taxi refunded ", "make a new ", "견적서 새로 ", "환율은 얼마 ", "견적 총액의 10% ", " ", "the last 2 corrections "):
            for frame in ("{}", "{}보여줘", "취소{}해줘", "how much is the {}"):
                talk = Talk(self)
                talk.submit(QUOTE)
                start = time.process_time()
                talk.submit(frame.replace("{}", piece * (20000 // len(piece))))
                if time.process_time() - start > 3:
                    slow.append((piece, frame))
        self.assertEqual(slow, [])

    def test_beside_a_schedule(self):
        """Dates blanked out side by side once made a run of blanks three patterns shared out in every way."""
        self.assertEqual(self.longest(190, "일정 짜줘: 조사 4일, 구축 6일, 시작일 2027-03-02"), [])


if __name__ == "__main__":
    unittest.main()
