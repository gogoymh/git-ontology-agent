"""Several pieces of work asked for in one message, each on a branch of its own (goa.apart), with a model connected too."""
import json
import time
import unittest

from goa import apart
from goa.agent import Agent
from goa.llm import LLM
from tests.say_and_check import check
from tests.spec_talk import Talk


class Counting(LLM):
    """A model that only counts what it was asked to work on."""
    name, offline, reads = "counting", False, False

    def __init__(self):
        self.works = 0

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        if system.startswith("Write a short"):
            return ""
        if "\nNew message: " in prompt:
            return json.dumps({"claims": []})
        self.works += 1
        return json.dumps({"done": True, "remaining": [], "claims": [{"id": "model.note", "type": "Decision", "value": "model", "label": "model", "depends_on": []}]})


ROWS = [(("견적은 수량 8개 단가 25000원, 급여는 기본급 200만원으로 계산해줘",), [], {"invoice.total": 220000, "payroll.net": 1940000}),
        (("급여는 기본급 200만원이고 견적은 수량 8개에 단가 25000원이야. 둘 다 해줘",), [], {"invoice.total": 220000, "payroll.net": 1940000}),
        (("민지랑 준호 급여 계산해줘. 민지는 기본급 200만원, 준호는 기본급 400만원",), [], {"list1.n1": 1940000, "list1.n2": 3880000})]


class Together(unittest.TestCase):
    def test_answers(self):
        check(self, ROWS)

    def test_two_quotes(self):
        for text in ("견적 두 개 만들어줘. 하나는 수량 8개 단가 25000원, 하나는 수량 4개 단가 5만원", "가나사 견적은 수량 8개 단가 25000원, 다라사 견적은 수량 4개 단가 5만원"):
            with self.subTest(text=text):
                talk = Talk(self, text)
                self.assertIn(220000, talk.values().values())
                self.assertEqual(len(talk.agent.tasks), 2)

    def test_what_is_one_piece_stays_whole(self):
        skills = Talk(self).agent.skills
        for text in ("견적서: 수량 8개, 단가 25000원", "견적은 어떻게 만들어?", "견적서: 램프 3개 개당 4만원, 선반 2개 개당 9만원", "급여 계산: 기본급 200만원, 시간외 5시간", "두 번째 견적 수량을 5개로 바꿔줘"):
            with self.subTest(text=text):
                self.assertEqual(apart.split(text, skills), [text])

    def test_quick_on_repeated_pieces(self):
        skills = Talk(self).agent.skills
        for piece in ("견적은 ", "수량 8개, ", "하나는 ", "민지는 기본급 1원, ", "A사 ", "그리고 ", "quote "):
            text = piece * (20000 // len(piece))
            start = time.process_time()
            apart.split(text, skills)
            apart.split(text[:400], skills)
            self.assertLess(time.process_time() - start, 3)


class WithAModel(unittest.TestCase):
    """GOA itself does what it can compute; the model is asked for the rest."""

    def talk(self, *messages, lang="ko"):
        talk = Talk(self, lang=lang)
        model = Counting()
        talk.agent = Agent(talk.path + "-m", llm=model, decision="local", lang=lang)
        return talk, model, [talk.say(m) for m in messages]

    def test_goa_does_these(self):
        for messages, needle in (((ROWS[0][0][0],), "1,940,000"), (("견적서: 수량 8개, 단가 25000원", "수량이 12개면?", "그걸로 해줘"), "330,000"), (("60만원의 25%는?", "거기서 5만원 빼면?"), "100,000"),
                                 (("견적서: 수량 8개, 단가 25000원", "수량 12개로 바꿔줘", "첫 번째 요청 때로 되돌려줘"), "220,000"), (("할 일: 우유 사기, 세탁소 가기", "다음에 뭐 하면 돼?"), "우유 사기"),
                                 (("월 이용료 14900원, 2년이면 얼마야?",), "357,600")):
            with self.subTest(messages=messages):
                _, model, said = self.talk(*messages)
                self.assertIn(needle, said[-1])
                self.assertEqual(model.works, 0)

    def test_two_jobs_in_english(self):
        talk, model, _ = self.talk("Make a quote for 8 units at 25000 won each and a payslip with base pay 2000000", lang="en")
        values = talk.values()
        self.assertEqual((values.get("invoice.total"), values.get("payroll.net"), model.works), (220000, 1940000, 0))

    def test_the_model_does_these(self):
        for text in ("블로그 글 초안 두 개 써줘", "할 일: 로그인 버그 고쳐줘", "그렇게 해줘", "이 저장소 테스트를 돌려줘"):
            with self.subTest(text=text):
                self.assertEqual(self.talk(text)[1].works, 1)


if __name__ == "__main__":
    unittest.main()
