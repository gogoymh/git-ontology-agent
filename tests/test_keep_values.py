"""A message that says what must not change changes nothing, with every built-in spec, for a trip, and with a model online."""
import os
import unittest
from unittest import mock as um

from goa import Agent, mock, negation
from tests.spec_talk import NUMBERS, SPECS, Talk, near, request, skill

QUOTE = "견적서: 수량 20개, 단가 15000원"


class Reading(unittest.TestCase):
    NAMES = ("수량", "단가", "할인율", "quantity", "price", "unit price")

    def test_kinds(self):
        for text, kind in (
                ("수량을 30으로 바꾸지 마", negation.KEEP), ("수량은 그대로 둬", negation.KEEP), ("수량은 그대로", negation.KEEP),
                ("단가는 건드리지 말아줘", negation.KEEP), ("수량을 바꾸면 안 돼", negation.KEEP), ("취소하지 마", negation.KEEP),
                ("Do not change the quantity to 30", negation.KEEP), ("Leave the price as it is", negation.KEEP),
                ("Could you not change the quantity to 30?", negation.KEEP), ("Don't cancel it", negation.KEEP),
                ("바꾸지 않으면 안 돼", negation.UNSURE), ("수량을 30으로 안 바꾸면 안 돼", negation.UNSURE),
                ("Don't not change the quantity", negation.UNSURE),
                ("수량을 30으로 바꿔줘", negation.NONE), ("Don't forget to change the quantity to 30", negation.NONE),
                ("Can't you change the quantity to 30?", negation.NONE), ("수량은 그대로 30이야?", negation.NONE)):
            with self.subTest(text=text):
                self.assertEqual(negation.read(text, self.NAMES).kind, kind)

    def test_the_rest_is_left_to_read(self):
        for text, left in (("수량은 그대로 두고 단가를 2만원으로 바꿔줘", "단가를 2만원으로 바꿔줘"),
                           ("수량 말고 단가를 2만원으로 바꿔줘", "단가를 2만원으로 바꿔줘"),
                           ("Keep the quantity as it is and set the unit price to 20000", "set the unit price to 20000")):
            with self.subTest(text=text):
                got = negation.read(text, self.NAMES)
                self.assertEqual((got.kind, got.text), (negation.EDIT, left))


class EverySpec(unittest.TestCase):
    def test_a_forbidden_change_moves_nothing(self):
        for lang, forbid in (("ko", "{} 값을 {}로 바꾸지 마"), ("en", "Do not change the {} to {}")):
            for name in SPECS:
                items = [i for n, i in NUMBERS if n == name]
                if not items:
                    continue
                talk = Talk(self, request(name, lang), lang=lang)
                before, head = talk.values(), talk.head()
                for item in items:
                    label = skill(name, lang).label(item["id"])
                    with self.subTest(spec=name, input=item["id"], lang=lang):
                        said = talk.say(forbid.format(label, near(before[item["id"]], item)))
                        self.assertIn("그대로" if lang == "ko" else "left it as it is", said)
                        self.assertEqual((talk.values(), talk.head()), (before, head))
                self.assertEqual(talk.agent.open_tasks(), [])


class Quote(unittest.TestCase):
    def test_only_the_other_value_changes(self):
        for text, qty, price in (("수량은 그대로 두고 단가를 2만원으로 바꿔줘", 20, 20000), ("수량 말고 단가를 2만원으로 바꿔줘", 20, 20000),
                                 ("단가는 그대로 두고 수량을 30개로 바꿔줘", 30, 15000), ("수량은 25개로, 단가는 그대로", 25, 15000)):
            with self.subTest(text=text):
                values = Talk(self, QUOTE, text)
                values = values.values()
                self.assertEqual((values["invoice.qty"], values["invoice.price"]), (qty, price))

    def test_a_double_negation_is_asked_about(self):
        talk = Talk(self, QUOTE)
        head = talk.head()
        self.assertIn("확실하지 않아", talk.say("수량을 30으로 바꾸지 않으면 안 돼"))
        self.assertEqual((talk.head(), talk.values()["invoice.qty"]), (head, 20))

    def test_open_work_goes_on_with_its_values(self):
        talk = Talk(self)
        talk.submit(QUOTE)
        self.assertIn("그대로", talk.submit("수량을 30으로 바꾸지 마"))
        self.assertIn("그대로", talk.submit("취소하지 마"))
        talk.agent.run()
        self.assertEqual(talk.values()["invoice.total"], 330000)


class Trip(unittest.TestCase):
    def test_offline(self):
        talk = Talk(self, "다음 주 부산 출장 일정 짜줘 예산 50만원")
        head = talk.head()
        for text in ("예산을 60만원으로 바꾸지 마", "대구로 바꾸지 마"):
            talk.say(text)
            self.assertEqual(talk.head(), head)
        self.assertEqual(talk.values()["constraint.budget"], "50만원")
        self.assertEqual(talk.values()["trip.city"], "부산")

    def test_online(self):
        env = {k: v for k, v in os.environ.items() if k not in mock.FAKE_KEYS and not k.startswith("GOA_")}
        with um.patch.dict(os.environ, {**env, "GOA_ENV_FILE": os.devnull}, clear=True), mock.session() as sim:
            talk = Talk(self)
            talk.agent = Agent(talk.path + "-online", llm="anthropic", decision="typesafe", lang="en")
            talk.say("Plan my Busan business trip next week")
            before, head, calls = talk.values(), talk.head(), len(sim.calls)
            for text in ("Don't change the city to Daegu", "Do not change the budget to 300,000 won", "Keep the hotel as it is"):
                with self.subTest(text=text):
                    talk.say(text)
                    self.assertEqual((talk.values(), talk.head(), len(sim.calls)), (before, head, calls))
            talk.say("Not Busan but Daegu")
            self.assertEqual(talk.values()["trip.city"], "Daegu")


if __name__ == "__main__":
    unittest.main()
