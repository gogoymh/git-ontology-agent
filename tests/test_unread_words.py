"""A change beside a word GOA does not know waits for a yes: nothing is stored until every word is read."""
import unittest

from goa import unread
from tests.spec_talk import Talk

LAMPS = "재고: 램프 40개, 선반 15개"
QUOTE = "견적서: 수량 8개, 단가 12000원"


def values(t):
    return {c.id: c.value for c in t.agent.repo.read_state("main")}


class Held(unittest.TestCase):
    def test_a_strange_word_changes_nothing_and_is_named(self):
        t = Talk(self, QUOTE)
        said = t.say("수량 11개 뚜벅콩했어")
        self.assertIn("뚜벅콩했어", said)
        self.assertEqual(values(t)["invoice.qty"], 8)
        t.say("응")
        self.assertEqual(values(t)["invoice.qty"], 11)
        self.assertEqual(values(t)["invoice.total"], 145200)   # 11 x 12,000 and 10% on top

    def test_a_list_and_english(self):
        t = Talk(self, LAMPS)
        self.assertIn("왈쿵했어", t.say("램프 33개 왈쿵했어"))
        self.assertEqual(values(t)["list1.a1"], 40)
        t = Talk(self, "Quote: 8 units at 12000 won each", lang="en")
        self.assertIn("snorfle", t.say("snorfle the quantity to 11"))
        self.assertEqual(values(t)["invoice.qty"], 8)
        t.say("yes please")
        self.assertEqual(values(t)["invoice.qty"], 11)

    def test_a_to_do_is_not_done_by_a_strange_word(self):
        t = Talk(self, "할 일: 창문 닦기, 책 반납")
        self.assertIn("쿨럭빔했어", t.say("책 반납 쿨럭빔했어"))
        self.assertFalse([k for k in values(t) if k.endswith(".done")])
        t.say("응")
        self.assertEqual(len([k for k in values(t) if k.endswith(".done")]), 1)

    def test_a_no_leaves_it(self):
        t = Talk(self, QUOTE, "수량 11개 뚜벅콩했어", "아니")
        self.assertEqual(values(t)["invoice.qty"], 8)
        t.say("응")
        self.assertEqual(values(t)["invoice.qty"], 8)


class Known(unittest.TestCase):
    NAMES = ["수량", "단가", "램프", "선반", "quantity", "price", "lamp"]

    def test_plain_words_hold_nothing_back(self):
        for text in ("미안한데 수량 11개로 다시 해줄래?", "고객이 수량을 11개로 늘려달라고 하셨어요", "단가 협의해서 9천원으로 정했어", "램프 3개 새로 사왔어요",
                     "수량을 11개로 하는 게 나을 것 같아", "선반 두 개는 고장나서 버렸어", "단가를 만 원만 내려주시면 감사하겠습니다", "수량 11개로 확정할게요",
                     "could you bump the quantity up to 11 please?", "the client says the price should be 9000", "we threw out two lamps this morning"):
            with self.subTest(text):
                self.assertEqual(unread.left(text, self.NAMES), [])

    def test_strange_words_are_found(self):
        for text, word in (("수량 11개 얄쿠했어", "얄쿠했어"), ("단가 9천원 볶아줘", "볶아줘"), ("quantity 11 gribbled", "gribbled")):
            with self.subTest(text):
                self.assertEqual(unread.left(text, self.NAMES), [word])


if __name__ == "__main__":
    unittest.main()
