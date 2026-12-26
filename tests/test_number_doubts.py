"""A number said in another unit is converted; one that fits no input, or two at once, is asked about and changes nothing."""
import unittest

from goa.ontology import State
from tests.spec_talk import SPECS, Talk, skill

QUOTE = "견적서: 수량 20개, 단가 15000원, 할인 10%"
LOAN = "대출 상환 계산: 대출금 3억원, 금리 4%, 30년"


class Units(unittest.TestCase):
    def test_converted(self):
        for ask, change, cid, value in (
                (LOAN, "240개월로 바꿔줘", "loan.years", 20), (LOAN, "상환 기간을 18개월로 바꿔줘", "loan.years", 1.5),
                ("대출 상환 계산: 대출금 3억원, 금리 4%, 240개월", "", "loan.years", 20),
                ("급여 계산: 월급 300만원", "연봉 4800만원으로 바꿔줘", "payroll.base", 4000000),
                ("사무실 이전: 직원 40명, 임대 36개월", "임대 기간을 2년으로 바꿔줘", "office.months", 24)):
            with self.subTest(ask=ask, change=change):
                self.assertEqual(Talk(self, *filter(None, (ask, change))).values()[cid], value)

    def test_every_unit_a_spec_converts(self):
        said = 0
        for name, spec in SPECS.items():
            for item in spec["inputs"]:
                for unit, (up, down) in item.get("convert", {}).items():
                    said += 1
                    self.assertGreater(up * down, 1, f"{name}: {unit} converts to itself")
        self.assertGreaterEqual(said, 7)


class Taken(unittest.TestCase):
    def test_read(self):
        for change, qty in (("수량을 30개로, 아니 40개로 바꿔줘", 40), ("아 30개요", 30), ("수량을 30개로 바꿨다가 다시 25개로 바꿔줘", 25),
                            ("40개 말고 35개로", 35)):
            with self.subTest(change=change):
                self.assertEqual(Talk(self, QUOTE, change).values()["invoice.qty"], qty)

    def test_read_in_english(self):
        quote = "Quote: 20 units at 15000 won"
        for change, qty, price in (("Make it thirty units", 30, 15000), ("Actually, twenty-five units please", 25, 15000),
                                   ("Change the unit price, not the quantity, to 20000", 20, 20000)):
            with self.subTest(change=change):
                values = Talk(self, quote, change, lang="en").values()
                self.assertEqual((values["invoice.qty"], values["invoice.price"]), (qty, price))


class Asked(unittest.TestCase):
    def test_a_change_that_cannot_be_read_changes_nothing(self):
        for change, said in (("할인을 0.15로 해줘", "0.15"), ("2박스로 바꿔줘", "박스"), ("50으로 바꿔줘", "가운데 무엇"),
                             ("20개 아니면 30개로 바꿔줘", "20개 아니면 30개")):
            with self.subTest(change=change):
                talk = Talk(self, QUOTE)
                before, head = talk.values(), talk.head()
                self.assertIn(said, talk.say(change))
                self.assertEqual((talk.values(), talk.head()), (before, head))

    def test_an_amount_of_discount_is_money_and_takes_the_place_of_the_percentage(self):
        # 10 x 15,000 - 30,000 = 120,000 and 10% on it
        self.assertEqual(Talk(self, "견적서: 수량 10개, 단가 15000원, 할인 3만원").values()["invoice.total"], 132000)
        # 20 x 15,000 - 30,000 = 270,000 and 10% on it: the 10% of discount there was is gone
        talk = Talk(self, QUOTE, "할인 3만원으로 바꿔줘")
        self.assertEqual((talk.values()["invoice.discount"], talk.values()["invoice.total"]), (0, 297000))

    def test_a_new_request_waits_instead_of_taking_the_default(self):
        for ask, cid in (("견적서 단가 15000원에 3박스", "invoice.qty"), ("견적서 써줘 20", "invoice.qty"),
                         ("대출 상환 계산: 대출금 3억원, 금리 0.04, 30년", "loan.rate")):
            with self.subTest(ask=ask):
                talk = Talk(self, ask)
                self.assertNotIn(cid, talk.values())
                self.assertEqual(len(talk.agent.open_tasks()), 1)

    def test_the_answer_finishes_the_work(self):
        talk = Talk(self, "견적서 단가 15000원에 3박스", "수량 30개로 해줘")
        self.assertEqual(talk.values()["invoice.total"], 495000)

    def test_a_number_no_input_uses_is_said(self):
        self.assertIn("30일", Talk(self).say("납기 30일로 견적서 단가 15000원"))

    def test_no_example_of_a_spec_is_doubted(self):
        for name, spec in SPECS.items():
            for e in spec["examples"]:
                s = skill(name, e["lang"])
                with self.subTest(spec=name, text=e["text"]):
                    self.assertEqual(s.refused(e["text"], State()), [])


if __name__ == "__main__":
    unittest.main()
