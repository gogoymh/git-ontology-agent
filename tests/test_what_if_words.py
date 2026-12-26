"""A what-if is worked out only when every word of it is known; what it works out is stored only when it is taken up."""
import json
import unittest

from goa.agent import Agent
from goa.llm import LLM
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 40개, 단가 25000원"          # 1,000,000 + 100,000 of VAT
EN_QUOTE = "Quote: 40 units at 25000 won each"


class Case(unittest.TestCase):
    def talk(self, first, *more):
        lang = "ko" if any("가" <= c <= "힣" for c in first) else "en"
        return Talk(self, first, *more, lang=lang)

    def still(self, talk, before):
        self.assertEqual(talk.values(), before)


class ForeignWordTest(Case):
    CASES = (("견적서: 수량 40개, 단가 25000원", "옆 가게가 21000원이면?"), (QUOTE, "창고비가 70만원이면?"), (QUOTE, "환불이 6개면?"),
             (EN_QUOTE, "what if our supplier asks 21000 won?"), ("대출 계산: 2억, 20년, 연 5%", "연봉이 6천만원이면?"))

    def test_its_number_goes_into_no_input_and_is_not_on_offer(self):
        for first, ask in self.CASES:
            with self.subTest(ask=ask):
                talk = self.talk(first)
                before = talk.values()
                talk.say(ask)
                self.still(talk, before)
                talk.say("그걸로 해줘" if talk.lang == "ko" else "go with that")
                self.still(talk, before)

    def test_the_word_is_named(self):
        self.assertIn("창고비", self.talk(QUOTE).say("창고비가 70만원이면?"))
        self.assertIn("supplier", self.talk(EN_QUOTE).say("what if our supplier asks 21000 won?"))

    def test_an_offer_made_before_it_is_gone(self):
        talk = self.talk(QUOTE)
        before = talk.values()
        talk.say("수량 60개면?")
        talk.say("창고비가 70만원이면?")
        talk.say("그걸로 해줘")
        self.still(talk, before)

    def test_a_plain_one_is_answered_at_once(self):
        self.assertIn("1,650,000", self.talk(QUOTE).say("수량 60개면?"))
        self.assertIn("880,000", self.talk(QUOTE).say("할인 20%면?"))
        self.assertIn("1,650,000", self.talk(EN_QUOTE).say("what if the quantity were 60?"))

    def test_a_trip_takes_no_other_money_for_its_budget(self):
        talk = self.talk("부산 출장 1박 2일 준비해줘")
        before = talk.values()
        self.assertIn("전세금", talk.say("전세금이 90만원이면?"))
        self.assertIn("빼면", talk.say("동료가 10만원 내면?"))
        self.still(talk, before)


class QuestionTest(Case):
    def test_it_stores_nothing(self):
        for ask in ("수량이 55개야?", "단가 31000원이면 비싼가?", "할인 15% 해도 괜찮을까?", "수량을 55개로 하면 손해야?"):
            with self.subTest(ask=ask):
                talk = self.talk(QUOTE)
                before = talk.values()
                talk.say(ask)
                self.still(talk, before)

    def test_an_order_asked_politely_is_done(self):
        for ask in ("수량 55개로 바꿔줄래?", "수량 55개로 해줄 수 있어?"):
            with self.subTest(ask=ask):
                self.assertEqual(self.talk(QUOTE, ask).values()["invoice.qty"], 55)


class MoreAndLessTest(Case):
    def test_it_starts_from_what_is_stored(self):
        for first, ask, want in ((QUOTE, "단가가 4000원 오르면?", "1,276,000"), (QUOTE, "15개 더 사면?", "1,512,500"), (QUOTE, "10개 덜 사면?", "825,000"),
                                 (QUOTE, "8개가 불량이면?", "880,000"), ("급여 계산: 기본급 400만원", "기본급이 50만원 깎이면?", "3,395,000"),
                                 (EN_QUOTE, "what if I order 15 more?", "1,512,500")):
            with self.subTest(ask=ask):
                talk = self.talk(first)
                before = talk.values()
                self.assertIn(want, talk.say(ask))
                self.still(talk, before)

    def test_paying_a_loan_early_takes_it_off_the_principal(self):
        loan = "대출 계산: 2억, 20년, 연 5%"
        self.assertEqual(self.talk(loan).say("4천만원 먼저 갚으면?").count("160,000,000"), 1)


class OnTopTest(Case):
    def total(self, *more):
        return self.talk(QUOTE, *more).values()["invoice.total"]

    def test_words_that_point_back_stand_on_the_last_what_if(self):
        talk = self.talk(QUOTE)
        talk.say("수량 60개면?")
        self.assertIn("1,320,000", talk.say("거기에 할인 20%까지 하면?"))
        self.assertIn("880,000", self.talk(QUOTE, "수량 60개면?").say("할인 20%면?"))    # without them: from what is stored
        self.assertIn("1,925,000", self.talk(QUOTE, "수량 60개면?").say("70개는?"))

    def test_all_one_or_none_of_it_is_taken_up(self):
        both = ("수량 60개면?", "거기에 할인 20%까지 하면?")
        self.assertEqual(self.total(*both, "둘 다 반영해줘"), 1320000)
        self.assertEqual(self.total(*both, "수량만 반영해줘"), 1650000)
        self.assertEqual(self.total(*both, "됐어, 그냥 둬"), 1100000)

    def test_both_after_two_apart(self):
        self.assertEqual(self.total("수량 60개면?", "할인 20%면?", "둘 다 반영해줘"), 1320000)
        self.assertEqual(self.total("수량 60개면?", "70개는?", "둘 다 반영해줘"), 1100000)     # one input cannot take two values

    def test_all_of_it_comes_from_one_request(self):
        talk = self.talk(QUOTE, "수량 60개면?", "거기에 할인 20%까지 하면?", "둘 다 반영해줘")
        state = talk.agent.repo.read_state("main")
        self.assertEqual((state.get("invoice.qty").from_, state.get("invoice.discount").from_), ("req.4", "req.4"))


class ModelTest(Case):
    def test_an_unread_one_goes_to_the_model(self):
        class Model(LLM):
            name, offline, reads, calls = "scripted", False, False, 0

            def complete(self, system, prompt, schema=None, max_tokens=1024):
                Model.calls += 1
                if system.startswith("Write a short"):
                    return ""
                note = {"id": "model.note", "type": "Decision", "value": "read", "label": "note", "depends_on": []}
                return json.dumps({"claims": []} if "\nNew message: " in prompt else {"done": True, "remaining": [], "claims": [note]})
        talk = self.talk(QUOTE)
        before = talk.values()
        talk.agent = Agent(talk.path, llm=Model(), decision="local", lang="ko")
        talk.say("수량 60개면?")
        self.assertEqual(Model.calls, 0)
        talk.say("창고비가 70만원이면?")
        self.assertGreater(Model.calls, 0)
        self.assertEqual({k: v for k, v in talk.values().items() if k.startswith("invoice.")}, before)


if __name__ == "__main__":
    unittest.main()
