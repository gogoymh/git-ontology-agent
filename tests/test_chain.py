"""Sums that go on from the last answer (goa.chain): one more step, or the same question with one part changed."""
import time
import unittest

from goa import chain
from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"
SPENT = "지출 목록: 김밥 9000원, 버스 3000원, 책 18000원"      # 30,000


def same(*rows):
    return [(messages, [needle], None) for messages, needle in rows]


class OneMoreStep(unittest.TestCase):
    def test_korean(self):
        check(self, same(
            (("60만원의 25%는?", "거기서 5만원 빼면?"), number(100000)), (("60만원의 25%는?", "여기에 2만 5천원 더하면 얼마야?"), number(175000)),
            (("60만원의 25%는?", "그걸 3으로 나누면?"), number(50000)), (("60만원의 25%는?", "그 금액의 10%는?"), number(15000)), (("60만원의 25%는?", "3배면 얼마야?"), number(450000)),
            (("60만원의 25%는?", "그거의 절반은?"), number(75000)), (("60만원의 25%는?", "부가세 10% 붙이면?"), number(165000)), (("60만원의 25%는?", "수수료 4% 떼면?"), number(144000)),
            (("60만원의 25%는?", "거기서 5만원 빼면?", "그걸 8로 나누면?", "거기에 500원 더하면?"), number(13000)),
            (("2000 / 7", "소수점 첫째 자리까지 반올림해줘"), number(285.7)), (("2000 / 7", "버림해줘"), number(285)), (("2000 / 7", "올림해줘"), number(286)), (("123456 + 0", "천 원 단위로 반올림해줘"), number(123000)),
            (("2000 / 7", "거기에 7 곱하면?"), number(2000)),       # the exact value goes on, not the two decimals shown
            (("1시간 50분에 45분 더하면?", "거기에 25분 더"), "3시간(?! ?\\d)"), (("1시간 50분에 45분 더하면?", "거기서 35분 빼면?"), "2시간(?! ?\\d)"),
            (("2027-03-01부터 30일 뒤는?", "거기서 2주 뒤는?"), "2027-04-14")))

    def test_english(self):
        check(self, same((("What is 25% of 600000?", "minus 50000?"), number(100000)), (("What is 25% of 600000?", "divide it by 3"), number(50000)), (("What is 25% of 600000?", "plus 10% tax"), number(165000)),
                         (("What is 25% of 600000?", "double that"), number(300000)), (("What is 25% of 600000?", "times 4"), number(600000)), (("2000 / 7", "round it to one decimal"), number(285.7)),
                         (("What is 25% of 600000?", "minus 50000?", "half of that"), number(50000))), lang="en")

    def test_beside_a_quote_the_sum_goes_on_and_the_quote_stays(self):
        check(self, same(((QUOTE, "60만원의 25%는?", "거기서 5만원 빼면?"), number(100000)), ((QUOTE, "합계 얼마야?", "거기서 2만원 빼면?"), number(200000))))

    def test_several_values_are_asked_about(self):
        check(self, same((("90만원을 2:1로 나누면?", "거기서 5만원 빼면?"), "600,000.*300,000.*함께 적어")))

    def test_a_division_by_zero_is_said(self):
        check(self, same((("60만원의 25%는?", "그걸 0으로 나누면?"), "0으로 나눌 수 없")))


class OnePartChanged(unittest.TestCase):
    def test_answers(self):
        check(self, same(
            (("60만원의 25%는?", "30%는?"), number(180000)), (("60만원의 25%는?", "80만원이면?"), number(200000)), (("5평은 몇 제곱미터야?", "20평은?"), "66\\.12"),
            (("50유로는 몇 원이야? 환율 1500원", "80유로는?"), number(120000)), (("2027-03-01부터 30일 뒤는?", "60일 뒤는?"), "2027-04-30"),
            (("90만원을 2:1로 나누면?", "60만원이면?"), "400,000.*200,000"), (("90만원을 3명이 나누면?", "그럼 6명이면?"), number(150000)),
            (("2027년 1월 4일부터 1월 15일까지 며칠이야?", "평일만 치면?"), "10일"),
            (("서울이 오전 9시면 파리는 몇 시야?", "도쿄는?"), "오전 9시"), (("우유 한 개 2700원, 하루 3개, 한 달 20일이면 얼마야?", "하루 2개로 줄이면?"), number(108000)),
            (("우유 한 개 2700원, 하루 3개, 한 달 20일이면 얼마야?", "하루 2개로 줄이면?", "10일이면?"), number(54000))))
        check(self, same((("What is 25% of 600000?", "and 30%?"), number(180000)), (("What is 25% of 600000?", "what about 5%?"), number(30000))), lang="en")

    def test_a_question_about_the_work_is_asked_of_it_as_it_is_now(self):
        check(self, same(((SPENT, "3명이서 나누면 한 사람당 얼마야?", "5명이면?"), number(6000)), ((SPENT, "3명이서 나누면 한 사람당 얼마야?", "5명이면?", "2명이면?"), number(15000))))


class NotAFollowUp(unittest.TestCase):
    def test_a_value_of_the_work_is_changed_as_before(self):
        check(self, [((QUOTE, "60만원의 25%는?", "수량 12개로 바꿔줘"), ["330,000"], {"invoice.total": 330000}), ((QUOTE, "60만원의 25%는?", "할인율 10%"), ["198,000"], {"invoice.total": 198000})])

    def test_with_nothing_before_it_nothing_is_made_up(self):
        talk = Talk(self)
        self.assertNotRegex(talk.say("거기서 3만원 빼면?"), r"\d,\d{3}원입니다")

    def test_what_an_answer_is_worth(self):
        for said, kept in (("150,000원입니다.", "150000 원"), ("6시간 30분(6.5시간)입니다.", "390 min"), ("2027-04-05 월요일입니다. 기준일은 오늘입니다.", "2027-04-05 day"),
                           ("600,000원, 300,000원입니다.", "600000 원 | 300000 원"), ("That is 171.43.", "171.43"), ("1인당 300,000원입니다.", "300000 원"), ("33.06㎡입니다.", "33.06 ㎡")):
            with self.subTest(said=said):
                self.assertEqual(chain.worth(said), kept)


class Quick(unittest.TestCase):
    def test_repeated_pieces(self):
        for piece in ("1만 ", "거기서 ", "그럼 ", "1,111,", "더 ", "3명 ", "and ", "1시간 "):
            for frame in ("{}", "거기에 {}더하면?", "{}이면?", "그걸 {}로 나누면?", "minus {}?"):
                text = frame.replace("{}", piece * ((chain.MAX_CHARS - len(frame)) // len(piece)))
                with self.subTest(text=text):
                    start = time.process_time()
                    for unit in ("", "min", "day", "원"):
                        chain._step(text, unit)
                    chain._changed(text, "우유 한 개 2700원, 하루 3개, 한 달 20일이면 얼마야? " * 6)
                    self.assertLess(time.process_time() - start, 0.5)


if __name__ == "__main__":
    unittest.main()
