"""With a model connected, GOA still answers and changes its own work; what is the model's stays with the model."""
import json
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.llm import LLM

QUOTE = "견적서: 수량 12개, 단가 20000원"


class Scripted(LLM):
    name = "scripted"
    offline = False
    reads = False

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        if system.startswith("Write a short"):
            return ""
        if "\nNew message: " in prompt:
            return json.dumps({"claims": []})
        return json.dumps({"done": True, "remaining": [], "claims": [
            {"id": "model.note", "type": "Decision", "value": "the model wrote this", "label": "note", "depends_on": []}]})


class Sides(unittest.TestCase):
    def talk(self, *messages):
        folder = tempfile.mkdtemp(prefix="goa-side-")
        self.addCleanup(shutil.rmtree, folder, True)
        agent = Agent(folder + "/c", llm=Scripted(), decision="local", lang="ko")
        said = ""
        for m in messages:
            said = " ".join(a.text for a in [*agent.submit(m), *agent.run()])
        return said, {c.id: c.value for c in agent.repo.read_state("main")}

    def test_goa_answers_about_its_own_work(self):
        for ask, needle in (("264000원 맞아?", "264,000"), ("50만원 넘어?", "236,000"), ("할인 0~10%까지 5% 간격으로 보여줘", "250,800"), ("한 줄로 요약해줘", "264,000")):
            with self.subTest(ask=ask):
                said, state = self.talk(QUOTE, ask)
                self.assertIn(needle, said)
                self.assertNotIn("model.note", state)

    def test_goa_changes_its_own_lists(self):
        said, state = self.talk("투두: 1. 원고 쓰기 2. 표 예매 3. 화분 물주기", "빵 사기 추가하고 표 예매는 지워줘")
        self.assertIn("빵 사기", said)
        self.assertNotIn("model.note", state)

    def test_the_model_keeps_what_is_not_goa_s(self):
        for ask in ("이 글 한 줄로 요약해줘: 어제 바다에 다녀왔다. 바람이 많이 불었다.", "파이썬으로 정렬 함수 짜줘", "조선 시대 역사를 정리해줘"):
            with self.subTest(ask=ask):
                self.assertIn("model.note", self.talk(QUOTE, ask)[1])


if __name__ == "__main__":
    unittest.main()
