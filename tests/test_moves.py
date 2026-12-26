"""Amounts sold, used, added or taken off move the value there is; an amount named as the new one replaces it."""
import time
import unittest

from goa import moves
from tests.spec_talk import Talk

STOCK = "재고: 귤 30개, 감 12개"
QUOTE = "견적서: 의자 4개 개당 12만원, 책상 2개 개당 30만원"


class Moves(unittest.TestCase):
    def left(self, *messages, lang="ko", ids=("list1.a1", "list1.a2")):
        got = Talk(self, *messages, lang=lang).values()
        return [got.get(x) for x in ids]

    def test_korean(self):
        for text, want in (("귤 4개랑 감 2개 팔았어", [26, 10]), ("귤 7개 팔고 감 세 개 더 들어왔어", [23, 15]), ("귤이 5개 상해서 버렸고 감은 1개 먹었어", [25, 11]), ("어제 귤 6개를 옆집에 줬어", [24, 12]),
                           ("귤 3개 팔고 감은 20개로 바꿔줘", [27, 20]), ("귤을 9개로 줄여줘", [9, 12]), ("귤 2개 팔고 감 전부 팔았어", [28, 0]), ("귤 절반 팔았어", [15, 12]), ("감 5개 팔았어. 몇 개 남았어?", [30, 7])):
            with self.subTest(text=text):
                self.assertEqual(self.left(STOCK, text), want)

    def test_english(self):
        for text, want in (("sold 3 oranges, 2 plums", [17, 6]), ("got 5 more plums and threw out an orange", [19, 13]), ("set oranges to 9 and plums to 4", [9, 4]), ("used half of the plums", [20, 4])):
            with self.subTest(text=text):
                self.assertEqual(self.left("Stock: oranges 20, plums 8", text, lang="en"), want)

    def test_quote(self):
        ids = ("list1.q1", "list1.u1", "list1.q2", "list1.u2")
        self.assertEqual(self.left(QUOTE, "의자 한 개 줄이고 책상 하나 추가해줘", ids=ids), [3, 120000, 3, 300000])
        self.assertEqual(self.left(QUOTE, "의자 단가 만원 내리고 책상 2개 추가해줘", ids=ids), [4, 110000, 4, 300000])
        self.assertEqual(self.left("Quote: 6 lamps at 40000 won each, 3 rugs at 90000 won each", "take 2 lamps off and add another rug", lang="en", ids=ids), [4, 40000, 4, 90000])

    def test_money_and_votes(self):
        self.assertEqual(self.left("지출 목록: 버스 1500원, 점심 9000원", "버스 500원 빼고 점심 2000원 더해줘"), [1000, 11000])
        self.assertEqual(self.left("투표: 산 4표, 바다 6표", "바다에서 두 표 빼고 산에 두 표 더해줘"), [6, 4])

    def test_more_than_there_is_changes_nothing(self):
        talk = Talk(self, STOCK)
        head = talk.head()
        said = talk.say("귤 2개 팔고 감 40개 팔았어")
        self.assertIn("감은 12개 남아 있어", said)
        self.assertIn("바꾼 것은 없습니다", said)
        self.assertEqual(talk.head(), head)

    def test_no_move(self):
        for text in ("귤은 안 팔았어", "귤 3개 팔면 얼마야?", "귤이 5개 남았어", "귤이랑 감 알려줘", "귤 20% 할인해줘"):
            with self.subTest(text=text):
                self.assertEqual(moves.read(text, ["귤", "감"]), [])

    def test_long_input_ends(self):
        for piece in ("귤 3개 팔고 ", "귤 ", "3개 ", "전부 ", "sold 3 ", "1,000", "사고 "):
            began = time.perf_counter()
            moves.read((piece * 20000)[:moves.MAX_CHARS], ["귤", "감"])
            moves.read((piece * 20000)[:20000], ["귤", "감"])
            self.assertLess(time.perf_counter() - began, 3)


if __name__ == "__main__":
    unittest.main()
