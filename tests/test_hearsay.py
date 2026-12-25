"""What somebody else says, what once was, and a thought still going on change no value; an order passed on does."""
import os
import tempfile
import unittest
from unittest import mock as um

from goa import mock
from goa.agent import Agent
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"
EN = "Invoice 8 units at 25,000 won each"
NO_CHANGE = ("옆 가게는 단가가 19000원이래", "작년에는 수량이 40개였어", "단가를 3만원으로 올리는 게 나을까?", "단가 3만원은 너무 비싼가?",
             "경쟁 업체는 40개를 18000원에 판대", "수량을 12개로 늘릴지 고민 중이야", "예전엔 단가가 21000원이었는데")
NO_CHANGE_EN = ("Our competitor charges 19,000 won", "Last year the quantity was 40", "Should I raise the price to 30,000 won?", "I heard another vendor sells at 18,000 won")
CHANGE = (("고객이 수량을 12개로 바꿔달래", "invoice.qty", 12), ("팀장님이 단가를 3만원으로 하재", "invoice.price", 30000), ("수량은 12개로 할게", "invoice.qty", 12))


def work(values):
    """The values of the work: what was heard is kept as a claim of its own (`heard.<n>`), beside them."""
    return {k: v for k, v in values.items() if not k.startswith("heard.")}


class Offline(unittest.TestCase):
    def test_no_value_moves(self):
        for lang, first, rows in (("ko", QUOTE, NO_CHANGE), ("en", EN, NO_CHANGE_EN)):
            talk = Talk(self, first, lang=lang)
            for text in rows:
                with self.subTest(text=text):
                    before = work(talk.values())
                    said = talk.say(text)
                    self.assertEqual(work(talk.values()), before)
                    self.assertNotRegex(said, r"처리할 수 없|can't handle")

    def test_what_is_passed_on_as_a_request_is_done(self):
        for text, cid, value in CHANGE:
            with self.subTest(text=text):
                talk = Talk(self, QUOTE)
                talk.say(text)
                self.assertEqual(talk.values()[cid], value)


class Online(unittest.TestCase):
    """The same with a model connected: the demo services stand in for it, and nothing leaves the machine."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="goa-heard-")
        self.addCleanup(folder.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(folder.name, "config"))
        for p in (um.patch.dict(os.environ, env, clear=True), mock.session()):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        self.agent = Agent(os.path.join(folder.name, "c"), llm="anthropic", decision="typesafe", lang="ko")
        self.say("부산 출장 일정 짜줘. 예산 50만원")

    def say(self, text):
        return " ".join(x.text for x in self.agent.submit(text) + self.agent.run())

    def values(self):
        return {c.id: c.value for c in self.agent.repo.read_state("main") if c.type != "Request" and not c.id.startswith("heard.")}

    def test_no_value_moves(self):
        before = self.values()
        self.assertTrue(before)
        for text in ("경쟁사는 예산이 90만원이래", "작년에는 예산이 70만원이었어", "예산을 80만원으로 올리는 게 좋을까?"):
            with self.subTest(text=text):
                self.say(text)
                self.assertEqual(self.values(), before)

    def test_a_thank_you_starts_no_work(self):
        before = self.values()
        for text in ("ㅋㅋㅋ", "정말 감사합니다 ㅎㅎ", "thanks a lot!"):
            with self.subTest(text=text):
                self.assertNotRegex(self.say(text), r"KTX|숙소")
                self.assertEqual(self.values(), before)

    def test_a_city_the_demo_has_nothing_for_is_not_made_up(self):
        before = self.values()
        said = self.say("목포로 바꿔줘")
        self.assertIn("목포", said)
        self.assertNotRegex(said, r"목포\s*(?:행|KTX)|KTX\([^)]*목포")
        self.assertEqual({k: v for k, v in self.values().items() if k.startswith(("hotel", "ktx"))},
                         {k: v for k, v in before.items() if k.startswith(("hotel", "ktx"))})


if __name__ == "__main__":
    unittest.main()
