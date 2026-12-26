"""Taking up what an answer only worked out (goa.adopt): stored as one correction when it is accepted, and never before."""
import time
import unittest

from goa import adopt
from tests.say_and_check import check
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"                                   # 220,000
ITEMS = "견적서: 램프 3개 개당 4만원, 선반 2개 개당 9만원"                       # 330,000


class Accepted(unittest.TestCase):
    def test_what_if(self):
        rows = [((QUOTE, "수량이 12개면 얼마야?", yes), ["330,000"], {"invoice.qty": 12, "invoice.total": 330000})
                for yes in ("그걸로 해줘", "네, 그렇게 바꿔 주세요", "좋아요 그걸로 할게요", "그대로 적용해줘", "반영해줘", "오케이 그걸로 가자", "응 그 조건으로 진행해줘")]
        rows += [((QUOTE, "단가를 20% 낮추면?", "그렇게 해줘"), ["176,000"], {"invoice.price": 20000}),
                 ((QUOTE, "수량 12개에 10% 할인하면?", "그걸로 확정해줘"), ["297,000"], {"invoice.qty": 12, "invoice.discount": 10}),
                 ((ITEMS, "선반 3개면 얼마야?", "그걸로 하자"), ["429,000"], {"list1.q2": 3, "list1.total": 429000}),
                 ((QUOTE, "수량이 12개면?", "20개면?", "그걸로 해줘"), ["550,000"], {"invoice.qty": 20})]
        check(self, rows)

    def test_english(self):
        opening = "Quote: 8 units at 25000 won each"
        check(self, [((opening, "what if the quantity were 12?", yes), ["330,000"], {"invoice.qty": 12}) for yes in ("yes, let's go with that", "ok apply that", "make it so", "do it please")]
              + [((opening, "compare 5, 10 and 15 units", "the second one"), ["275,000"], {"invoice.qty": 10})], lang="en")

    def test_one_of_several(self):
        check(self, [((QUOTE, "수량 5개, 10개, 15개 비교해줘", "두 번째 걸로 해줘"), ["275,000"], {"invoice.qty": 10}), ((QUOTE, "수량 5개, 10개, 15개 비교해줘", "마지막 걸로 하자"), ["412,500"], {"invoice.qty": 15}),
                     ((QUOTE, "수량 5개, 10개, 15개 비교해줘", "그걸로 해줘"), ["어느 것", "1\\. "], None), ((QUOTE, "수량 5개, 10개, 15개 비교해줘", "네 번째 걸로 해줘"), ["3가지"], None)])

    def test_with_other_questions_in_between(self):
        check(self, [((QUOTE, "수량이 12개면?", "단가가 얼마지?", "20만원의 10%는?", "아까 그걸로 바꿔줘"), ["330,000"], {"invoice.qty": 12})])

    def test_it_is_one_correction_of_the_request_that_accepts(self):
        talk = Talk(self, QUOTE, "수량이 12개면?")
        before = talk.values()
        talk.say("그걸로 해줘")
        state = talk.agent.repo.read_state("main")
        self.assertEqual((state.get("invoice.qty").from_, state.get("invoice.price").from_), ("req.3", "req.1"))
        talk.say("되돌려줘")
        self.assertEqual({k: v for k, v in talk.values().items() if "#" not in k}, before)

    def test_after_a_restart(self):
        talk = Talk(self, QUOTE, "수량이 12개면?")
        talk.agent = type(talk.agent)(talk.path, lang="ko")
        self.assertIn("330,000", talk.say("그걸로 해줘"))


class NotAccepted(unittest.TestCase):
    def test_these_change_nothing(self):
        check(self, [((QUOTE, "수량이 12개면?", text), [], None) for text in ("그걸로 하지 마", "그렇게 하면 얼마나 비싸져?", "고마워", "그걸로 하면 부가세는 얼마야?")])

    def test_nothing_was_offered(self):
        check(self, [((QUOTE, "그렇게 해줘"), ["무엇을 반영"], None), ((QUOTE, "단가가 얼마지?", "그걸로 확정"), ["무엇을 반영"], None)])

    def test_the_work_was_changed_since(self):
        check(self, [((QUOTE, "수량이 12개면?", "단가를 3만원으로 바꿔줘", "그걸로 해줘"), ["단가가 바뀌었습니다", "수량을 12"], None)])

    def test_words_that_are_no_acceptance(self):
        for text in ("그걸로 하지 마", "그렇게 하면?", "좋아", "응", "고마워", "그걸 5로 나누면?", "그 가격이면 좋겠어?", "수량을 그걸로", "apply for a job", "don't apply it", "take it off the list"):
            with self.subTest(text=text):
                self.assertIsNone(adopt.read(text))

    def test_quick_on_repeated_pieces(self):
        for piece in ("응 ", "그걸로 ", "좋아, ", "ok ", "그 ", "하자 "):
            text = piece * (20000 // len(piece))
            start = time.process_time()
            adopt.read(text)
            adopt.read(text[:adopt.MAX_CHARS])
            self.assertLess(time.process_time() - start, 0.5)


if __name__ == "__main__":
    unittest.main()
