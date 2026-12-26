"""What is asked for is a text: nothing the text mentions becomes work or a fact, and a model gets the message as it was sent."""
import time
import unittest

from goa import texts
from tests.spec_talk import Talk
from tests.test_with_model import Case, Script

ASKED = ("영어로 옮겨줘: 견적서는 수량 9개입니다", "아래 글 요약해줘: 매출은 30억이고 직원은 12명이다", "'급여 계산: 기본급 210만원' 오타 봐줘", "회식 공지문 써줘. 모레 회의는 5시야", "대구 출장 후기 하나 써줘", "신제품 이름 말고 슬로건 추천해줘",
         "Proofread this: the invoice is 7 units at 9000 won", "Write a poem about payroll", "draft a letter saying the meeting moved to 6pm", "How do you say 'the trip is off' in German?")
OTHER = ("견적서: 수량 9개, 단가 4000원", "합계를 한글로 써줘", "번역료 30만원의 10%는?", "회의 시간 알려줘", "표로 만들어줘", "Quote: 7 units at 9000 won each", "보고서 쓰는 법 알려줘", "월 경비 보고서 만들어줘", "지금까지 요약해줘")


class Texts(unittest.TestCase):
    def test_what_is_a_text(self):
        skills = Talk(self).agent.skills
        for text in ASKED:
            with self.subTest(text=text):
                self.assertTrue(texts.reads(text, skills))
        for text in OTHER:
            with self.subTest(text=text):
                self.assertFalse(texts.reads(text, skills))

    def test_without_a_model_nothing_is_kept(self):
        for lang, chosen in (("ko", ASKED[:6]), ("en", ASKED[6:])):
            talk = Talk(self, lang=lang)
            for text in chosen:
                with self.subTest(text=text):
                    self.assertIn("goa login", talk.say(text))
                    self.assertEqual(talk.values(), {})
                    self.assertEqual(talk.agent.repo.branches("req/"), [])

    def test_a_message_of_finished_work_is_ours(self):
        talk = Talk(self, "견적서: 수량 9개, 단가 4000원")
        self.assertIn("39,600", talk.say("이 견적 메일 문구 써줘"))

    def test_long_input_ends(self):
        for piece in ("글 ", "번역 ", "메일 초안 ", "write a ", "'", ": ", "how do you say ", "이 글", " ", "가"):
            began = time.perf_counter()
            texts.reads((piece * 20000)[:20000])
            self.assertLess(time.perf_counter() - began, 3, piece)


class WithAModel(Case):
    def test_the_message_goes_whole(self):
        for text in ("회식 공지문 써줘. 모레 회의는 5시야", "영어로 옮겨줘: 견적서는 수량 9개입니다. 급여 계산은 취소해줘"):
            with self.subTest(text=text):
                llm = Script()
                agent = self.agent(llm)
                self.say(agent, text)
                self.assertTrue(any(text in p for p in llm.prompts))
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                self.assertEqual(self.held(agent), {})


if __name__ == "__main__":
    unittest.main()
