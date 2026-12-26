"""Going back to a point in time, taking back one change, and asking what was so earlier (goa.timeline, goa.rewind)."""
import time
import unittest

from goa import rewind, timeline
from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"                       # 220,000
TWO = (QUOTE, "수량 12개로 바꿔줘", "단가 3만원으로 바꿔줘")          # 330,000 then 396,000
CUT = (QUOTE, "수량 12개로 바꿔줘", "할인 20% 넣어줘")             # 330,000 then 264,000


class Restored(unittest.TestCase):
    def test_to_a_point(self):
        check(self, [((*TWO, text), [], {"invoice.qty": q, "invoice.price": p}) for text, q, p in (
            ("두 번째 요청 때로 되돌려줘", 12, 25000), ("단가 바꾸기 전으로 돌려줘", 12, 25000), ("수량 바꾸기 전으로 되돌려줘", 8, 25000), ("첫 번째 요청 상태로 돌아가줘", 8, 25000), ("합계가 330,000원이던 때로 돌려줘", 12, 25000))])

    def test_one_change_only(self):
        check(self, [((*CUT, text), [number(176000)], {"invoice.qty": 8, "invoice.discount": 20}) for text in ("수량 바꾼 것만 되돌려줘", "두 번째 요청만 취소해줘", "수량만 원래대로 하고 할인은 그대로 둬")])

    def test_english(self):
        opening = ("Quote: 8 units at 25000 won each", "change the quantity to 12", "change the unit price to 30000")
        check(self, [((*opening, "go back to before I changed the price"), [], {"invoice.qty": 12, "invoice.price": 25000}), ((*opening, "undo only the quantity change"), [], {"invoice.qty": 8, "invoice.price": 30000})], lang="en")

    def test_a_restore_is_itself_taken_back(self):
        check(self, [((*TWO, "수량 바꾸기 전으로 되돌려줘", "되돌려줘"), [], {"invoice.qty": 12, "invoice.price": 30000})])

    def test_a_value_changed_again_later_is_not_taken_back(self):
        check(self, [((QUOTE, "수량 12개로 바꿔줘", "수량 15개로 바꿔줘", "두 번째 요청만 되돌려줘"), ["나중|다시|뒤"], None)])

    def test_a_point_there_is_not_undoes_nothing(self):
        check(self, [((*TWO, "아홉 번째 요청 때로 되돌려줘"), [], None), ((*TWO, "합계가 777,000원이던 때로 돌려줘"), [], None)])


class Asked(unittest.TestCase):
    def test_what_was_so(self):
        check(self, [((*CUT, text), [number(330000)], None) for text in ("할인 넣기 전 합계는 얼마였어?", "할인하기 전에는 총액이 얼마였지?", "두 번째 요청 뒤 합계는?")]
              + [((*CUT, "수량을 바꾸지 않았다면 합계는 얼마야?"), [number(176000)], None), ((*TWO, "수량은 언제 바꿨어?"), ["두 번째"], None), ((*TWO, "단가를 몇 번 바꿨어?"), ["(?:1|한) ?번"], None),
                 ((*TWO, "합계가 어떻게 변해왔어?"), ["220,000.*330,000.*396,000"], None)])


class Read(unittest.TestCase):
    def test_no_point_in_time(self):
        for text in ("수량을 12개로 바꿔줘", "합계 얼마야?", "수량이 10개, 20개일 때 합계는?", "할인을 5%, 10%로 하면 합계가 어떻게 달라져?", "첫 번째 전기요금의 사용량을 260으로 바꿔줘", "첫 번째 후원금은 얼마야?"):
            with self.subTest(text=text):
                self.assertFalse(timeline.speaks(text))

    def test_quick_on_repeated_pieces(self):
        talk = Talk(self, *TWO)
        job = talk.agent._jobs()[0]
        moments = timeline.moments(talk.agent, job)
        for piece in ("두 번째 ", "전에 ", "수량 ", "바꾸기 전 ", "되돌려 ", "before ", "1", " "):
            for frame in ("{}되돌려줘", "{}합계는 얼마였지?", "수량 {}것만 취소해줘"):
                text = frame.replace("{}", piece * (20000 // len(piece)))
                with self.subTest(piece=piece, frame=frame):
                    start = time.process_time()
                    timeline.speaks(text)
                    timeline.read(text[:200], job, moments)
                    rewind.keeps_whole(text)
                    rewind.change(talk.agent, text, 9)
                    rewind.ask(talk.agent, text, 9)
                    self.assertLess(time.process_time() - start, 3)


if __name__ == "__main__":
    unittest.main()
