"""The kinds of list GOA-35 added, a budget that says what is left, the new calculators, and a short screen."""
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

RECIPE = "레시피 2인분: 밀가루 150g, 우유 80g, 계란 1개"
STOCKS = "포트폴리오: 주식 800만원, 채권 200만원"
SUBS = "구독 목록: 음악 9000원, 신문 15000원"
RISKS = "위험 목록: 납기 지연 확률 20% 피해 500만원, 서버 장애 확률 50% 피해 400만원"
AGENDA = "회의 안건: 인사 10분, 실적 25분"
ROSTER = "근무표: 월 한지우, 화 오세훈"
GOALS = "목표: 가입 목표 200명 현재 50명"
SPENT = "지출 목록: 책 21000원, 버스 4500원"
DATED = "지출: 3/2 책 21000원, 3/3 버스 4500원, 3/3 점심 9000원"


class Lists(unittest.TestCase):
    def test_answers(self):
        check(self, [((RECIPE, "6인분이면 밀가루 얼마나 필요해?"), [number(450)], None), ((STOCKS, "비중 알려줘"), ["80", "20"], None), ((SUBS, "1년이면 얼마야?"), [number(288000)], None),
                     ((RISKS, "제일 큰 위험은 뭐야?"), ["서버 장애"], None), ((AGENDA, "오후 2시에 시작하면 언제 끝나?"), ["2시 35분|14:35"], None), ((ROSTER, "화요일은 누구야?"), ["오세훈"], None),
                     ((GOALS, "가입은 얼마나 더 필요해?"), [number(150)], None), ((DATED, "3월 3일에 얼마 썼어?"), [number(13500)], None),
                     ((SPENT, "예산은 4만원이야", "얼마 남았어?"), [number(14500)], None), (("체크리스트: 텐트, 랜턴, 물", "랜턴 챙겼어", "뭐 남았어?"), [r"텐트[\s\S]*물"], None)])

    def test_changes(self):
        for messages, needle in (((RECIPE, "8인분으로 바꿔줘"), number(600)), ((SUBS, "신문 해지했어"), number(9000)), ((AGENDA, "실적을 40분으로 바꿔줘"), "50 ?분"),
                                 ((SPENT, "환불 2000원 받았어"), number(23500)), (("원가표: 재료비 4000원, 인건비 1500원", "인건비를 2500원으로 바꿔줘"), number(6500))):
            with self.subTest(messages=messages):
                self.assertRegex(Talk(self, *messages[:-1]).say(messages[-1]), needle)

    def test_undone(self):
        talk = Talk(self, RECIPE)
        before = {k: v for k, v in talk.values().items() if "#" not in k}
        talk.say("8인분으로 바꿔줘")
        talk.say("되돌려줘")
        self.assertEqual({k: v for k, v in talk.values().items() if "#" not in k}, before)


class Calculators(unittest.TestCase):
    def test_results(self):
        for text, needles in (("퇴직금 계산: 월급 200만원, 근속 4년", [number(8000000), "단순"]), ("전기요금 계산: 사용량 250kWh, 단가 100원", [number(25000)]), ("주휴수당 계산: 시급 12000원, 주 20시간", [number(48000), "단순"]),
                              ("주식 손익 계산: 매수가 20000원, 매도가 25000원, 50주", [number(250000)]), ("환불 계산: 결제액 6만원, 이용일 5일, 전체 30일", [number(50000)]),
                              ("A/B 테스트 계산: A 방문 500명, A 전환 10명, B 방문 500명, B 전환 30명", ["2%", "6%"])):
            with self.subTest(text=text):
                said = Talk(self).say(text)
                for needle in needles:
                    self.assertRegex(said, needle)


class Screen(unittest.TestCase):
    def ask(self, folder, *more):
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("GOA_")}, "NO_COLOR": "1"}
        return subprocess.run([sys.executable, "-m", "goa", "ask", "--llm", "offline", "--decision", "local", "--lang", "ko", "--repo", folder + "/c", *more], capture_output=True, text=True, env=env).stdout

    def test_only_what_matters_unless_asked(self):
        with tempfile.TemporaryDirectory(prefix="goa-screen-") as folder:
            short = self.ask(folder, "견적서: 수량 8개, 단가 25000원")
        with tempfile.TemporaryDirectory(prefix="goa-screen-") as folder:
            full = self.ask(folder, "--verbose", "견적서: 수량 8개, 단가 25000원")
        said = [len(re.findall(r"^ *Agent \(", x, re.M)) for x in (short, full)]
        self.assertLessEqual(said[0], 2)
        self.assertGreater(said[1], said[0])
        self.assertIn("220,000", short)


class LongInput(unittest.TestCase):
    PIECES = {"blank": " ", "digit": "3", "list": "책 21000원, ", "rule": "수량이 40개 이상이면 ", "quote": "> 수량을 9개로 바꿔줘\n", "name": "가온 견적 ", "round": "만원 단위로 ", "delete": "지워줘 ", "percent": "확률 20% ", "day": "3/2 "}
    FRAMES = ("{}", "지출 목록: {}", "수량이{}40개 이상이면 할인 5% 적용해줘", "레시피 {}인분: 우유 80g", "합계가 최소 {}원이 되려면 수량 몇 개야?", "예산은 {}원이야")

    def longest(self, size):
        slow = []
        for name, piece in self.PIECES.items():
            for frame in self.FRAMES:
                talk = Talk(self, SPENT)
                start = time.process_time()
                talk.say(frame.replace("{}", piece * (size // len(piece))))
                spent = time.process_time() - start
                if spent > 3:
                    slow.append((name, frame, round(spent, 1)))
        return slow

    def test_two_hundred_characters(self):
        self.assertEqual(self.longest(180), [])

    def test_two_thousand_characters(self):
        self.assertEqual(self.longest(2000), [])

    def test_twenty_thousand_characters(self):
        self.assertEqual(self.longest(20000), [])


if __name__ == "__main__":
    unittest.main()
