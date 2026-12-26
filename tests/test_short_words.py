"""A list with no name, facts put together, and a few words after finished work. Expected numbers were worked out by hand."""
import time
import unittest

from goa import across, facts, handover, inquiry, listfollow, shortly, tally, unnamed
from tests.spec_talk import Talk

QUOTE = "견적서: 램프 6개 개당 4만원, 러그 3개 개당 9만원"
ONE, PAY = "견적서: 수량 12개, 단가 7000원", "급여 계산: 기본급 260만원"


class Case(unittest.TestCase):
    def last(self, *messages, lang="ko"):
        talk = Talk(self, *messages[:-1], lang=lang)
        self.before = talk.values()
        said = talk.say(messages[-1])
        self.after = talk.values()
        return said

    def asked(self, rows, lang="ko", stored=False):
        for *messages, want in rows:
            with self.subTest(messages=messages):
                self.assertRegex(self.last(*messages, lang=lang), want)
                if not stored:
                    self.assertEqual(self.before, self.after)


class Unnamed(Case):
    def test_answers(self):
        food = "커피 4500원, 빵 3000원, 우유 2800원"
        teams = "1팀 매출 4억, 2팀 매출 2억5천만원, 3팀 매출 1억"
        self.asked(((food, "합계는?", "10,300"), (food, "빵 비중은?", r"29\.1%"), (food, "총 만원 맞추려면 빵은 얼마여야 해?", "2,700"), (teams, "제일 적게 판 팀은?", "3팀"), (teams, "합계는?", "750,000,000"),
                    ("국어 85점, 수학 92점, 영어 78점", "평균은?", "85"), ("철수는 80점, 영희는 90점 맞았어", "1등은?", "영희"), ("지난달 생활비: 월세 60만, 통신비 5만5천, 식비 40만", "총 얼마야?", "1,055,000"),
                    ("구독자 목표 5000명, 현재 1250명", "달성률은?", "25%"), ("귤 4개 1500원씩, 감 5개 1000원씩", "합계 얼마야?", "11,000")))
        self.asked((("bread 3000 won, milk 2800 won", "how much in total?", "5,800"), ("Ann 71 points, Bob 64 points", "who is first?", "Ann")), lang="en")

    def test_no_list(self):
        for text in ("보증금 1억, 월세 60만", "단가 9000원, 배송비 3000원", "아메리카노 4500원", "키 175cm, 몸무게 70kg", "Make it 600,000 won, not 500,000 won", "커피 4500원, 빵 3000원 중 뭐가 싸?", "서울, 부산, 대구"):
            with self.subTest(text=text):
                self.assertIsNone(unnamed.read(text))


class Facts(Case):
    def test_put_together(self):
        budget = ("이번 달 예산은 200만원이야", "마케팅에 45만원 썼어", "80만원 더 썼어")
        note = "회의 메모: 장소 3층 회의실, 참석자 5명, 다음 회의 4월 2일"
        minutes = "회의록 정리해줘: 지훈은 수요일까지 배포, 소라는 목요일까지 문서. 일정은 4월 말로 확정."
        self.asked(((*budget, "얼마 남았어?", "750,000원 남았습니다.*200만원"), (*budget, "얼마 썼어?", "1,250,000"), ("팀원은 8명이야", "회식비는 64만원이야", "인당 회식비는 얼마야?", "80,000원.*64만원 ÷ 팀원 8명"),
                    ("회원 수는 25명이고 회비는 100만원이야", "1인당 회비는?", "40,000"), (note, "장소 어디야?", "3층 회의실"), (note, "회의 메모 보여줘", "(?s)3층.*5명.*4월 2일"), (minutes, "지훈이 맡은 일은 뭐야?", "수요일까지 배포"),
                    (minutes, "일정 언제야?", "4월 말"), ("시작일은 2027년 3월 1일이고 기간은 3개월이야", "언제 끝나?", "5월 31일"), ("사무실은 3층이야", "내가 말한 거 다 보여줘", "사무실: 3층")))
        self.asked((("Our budget is 3 million won", "we spent 700000", "we also spent another 500000", "how much is left?", "1,800,000"), ("The shop opens at 10 am", "when does the shop open?", "10 am")), lang="en")

    def test_the_last_amount_is_taken_back(self):
        self.asked((("예산은 90만원이야", "20만원 썼어", "30만원 썼어", "방금 거 취소해줘", "얼마 남았어?", "700,000원"),))

    def test_over_the_budget(self):
        self.asked((("예산은 10만원이야", "13만원 썼어", "얼마 남았어?", "30,000원 넘게"),))


class After(Case):
    def test_a_change_in_few_words(self):
        for first, text, key, want in ((QUOTE, "램프 8개", "list1.total", 649000), (QUOTE, "램프를 8개로", "list1.total", 649000), (QUOTE, "러그는 빼고", "list1.total", 264000), (ONE, "음 부가세 별도로 해줘", "invoice.total", 84000),
                                       ("대출 계산해줘", "2억", "loan.amount", 200000000), ("부산 출장 계획 짜줘", "예산 50만원", "constraint.budget", "50만원")):
            with self.subTest(text=text):
                self.last(first, text)
                self.assertEqual(self.after.get(key), want)

    def test_two_results(self):
        self.asked(((ONE, PAY, "급여랑 견적 합계 더하면 얼마야?", "2,614,400"), (ONE, PAY, "견적이 실수령액보다 얼마나 적어?", "2,429,600"), (ONE, "할인율이 5%일 때와 25%일 때 차이는?", "18,480"),
                    (PAY, "기본급의 20% 저축하면 2년에 얼마야?", "12,480,000")))

    def test_shown_and_written(self):
        self.asked(((ONE, "거래처에 보낼 메일로 써줘", r"(?s)안녕하세요.*12개.*92,400"), (ONE, "영어로 보여줘", r"(?s)quantity 12.*92,400"), (QUOTE, "영어로 보여줘", r"(?s)grand total 561,000")))
        self.asked((("Quote: 12 units at 7000 won each", "show it in Korean", r"(?s)수량 12.*92,400"),), lang="en")

    def test_a_question_keeps_its_words(self):
        self.assertIn("그런데 환율 얼마야?", self.last(ONE, "그런데 환율 얼마야?"))


class LongInput(Case):
    def test_ends(self):
        """Messages as long as each reader takes, and far longer."""
        talk = Talk(self, ONE, "예산은 90만원이야", "커피 4500원, 빵 3000원")
        for size in (58, 118, 158, 398, 998, 20000):
            for piece in ("커피 ", "3", " ", "가", "a ", "10% ", "1,0", "커피 4500원, ", "가 1점, "):
                for frame in ("{}", "총 {}얼마 남았어?", "할인율이 5%{}일 때 차이는?", "커피를{}3개로", "영어로{}보여줘"):
                    text = frame.replace("{}", piece * (size // len(piece)))[:size]
                    began = time.process_time()
                    for read in (lambda: shortly.full(talk.agent, text), lambda: across.answer(talk.agent, text, 9), lambda: handover.answer(talk.agent, text, 9), lambda: facts.told(text[:160]),
                                 lambda: tally.answer(talk.agent, text, 9, talk.agent.repo.read_state("main"), inquiry._Words("ko")), lambda: unnamed.read(text[:unnamed.MAX_CHARS]), lambda: listfollow._AIM.search(text[:200])):
                        read()
                    self.assertLess(time.process_time() - began, 3, (size, piece, frame))


if __name__ == "__main__":
    unittest.main()
