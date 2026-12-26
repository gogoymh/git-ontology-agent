"""Several pieces of work are open: a stop, a new value, a question and a resume reach the ones the sentence means."""
import time
import unittest

from goa import steering, targets
from goa.targets import EXCEPT, GROUP, MANY, MISSING, NAMED, NONE, Work
from tests.spec_talk import Talk

QUOTE, PAY, TRIP = "견적서: 수량 12개, 단가 7000원", "급여 계산: 기본급 260만원", "부산 출장 계획 짜줘"
WORKS = [Work(1, ("견적", "견적서"), "견적"), Work(2, ("급여", "월급"), "급여"), Work(5, ("출장", "부산"), "출장")]


class Reader(unittest.TestCase):
    def test_which_work(self):
        for text, numbers, how in (("급여랑 출장 접자", (2, 5), NAMED), ("세 번째 거", (5,), NAMED), ("맨 마지막 작업", (5,), NAMED), ("셋 다", (1, 2, 5), GROUP), ("월급만 놔두고 싹 다", (1, 5), EXCEPT),
                                   ("출장 제외하고 모두", (1, 2), EXCEPT), ("R5", (5,), NAMED), ("R9", (), MISSING), ("네 번째 작업", (), MISSING), ("둘 다", (1, 2, 5), MANY), ("점심 메뉴", (), NONE)):
            with self.subTest(text=text):
                self.assertEqual(targets.read(text, WORKS)[:2], (numbers, how))

    def test_one_name_of_two(self):
        two = [Work(1, ("quote",), "a"), Work(4, ("quote",), "b"), Work(6, ("payslip",), "c")]
        for text, numbers, how in (("the quote", (1, 4), MANY), ("the second quote", (4,), NAMED), ("the last one", (6,), NAMED), ("everything but the payslip", (1, 4), EXCEPT), ("all of them", (1, 4, 6), GROUP)):
            with self.subTest(text=text):
                self.assertEqual(targets.read(text, two)[:2], (numbers, how))

    def test_long_input_ends(self):
        for piece in ("견적 ", "견적만 ", "둘 다 ", "첫 번째 ", "취소 ", "R1", "the quote and ", "계속 ", "1,0", "다", " ", "언제 "):
            text = (piece * 20000)[:20000]
            began = time.perf_counter()
            for t in (text, text[:targets.MAX_CHARS]):
                targets.read(t, WORKS)
                for p in (steering._HALT, steering._NO_HALT, steering._FAR, steering._GO_ON, steering._BACK, steering._AGAIN, steering._STOPPED, steering._PIECE, steering._SUBJECT):
                    p.sub(" ", t)
                for p in (steering._RATHER, steering._A_VALUE, steering._FRONT):
                    p.match(t)
            self.assertLess(time.perf_counter() - began, 3, piece)


class Case(unittest.TestCase):
    def open(self, *messages, lang="ko"):
        talk = Talk(self, lang=lang)
        for m in messages:
            talk.said = talk.submit(m)
        return talk

    def branches(self, talk):
        return [t.n for t in talk.agent.open_tasks()]

    def after(self, talk, *ids):
        talk.agent.run()
        return [talk.values().get(x) for x in ids]


class Stops(Case):
    def test_only_what_is_meant(self):
        for text, left in (("급여하고 출장은 접자", [1]), ("출장만 놔두고 싹 다 중단해줘", [3]), ("세 번째 거 그만해", [1, 2]), ("셋 다 필요 없어", []), ("급여는 하지 마", [1, 3])):
            with self.subTest(text=text):
                talk = self.open(QUOTE, PAY, TRIP, text)
                self.assertEqual(self.branches(talk), left)
                self.assertEqual({f"cancelled/req/{n}" for n in {1, 2, 3} - set(left)}, set(talk.agent.repo.branches("cancelled/")))

    def test_nothing_stops(self):
        for text in ("급여는 중단하지 마", "급여를 취소하면 수수료가 있어?", "네 번째 작업 취소해줘", "둘 다 취소해줘"):
            with self.subTest(text=text):
                talk = self.open(QUOTE, PAY, TRIP, text)
                self.assertFalse(talk.agent.repo.branches("cancelled/"))

    def test_two_of_one_name_are_asked_about(self):
        talk = self.open(QUOTE, "견적서 하나 더: 수량 3개, 단가 9000원", "견적 취소해줘")
        self.assertIn("R1 견적", talk.said)
        self.assertEqual(self.branches(talk), [1, 2])
        talk.submit("두 번째 거")
        self.assertEqual(self.branches(talk), [1])

    def test_a_stop_and_a_value(self):
        talk = self.open(QUOTE, PAY, "급여는 취소하고 수량은 15개로 해줘")
        self.assertEqual(self.after(talk, "invoice.total", "payroll.net"), [115500, None])

    def test_a_value_taken_back(self):
        talk = self.open(QUOTE, "할인 20% 넣어줘", "할인은 취소해줘")
        self.assertEqual(self.after(talk, "invoice.discount", "invoice.total"), [0, 92400])


class Values(Case):
    def test_to_the_work_that_has_it(self):
        ids = ("invoice.total", "payroll.net")
        for text, want in (("기본급을 310만원으로", [92400, 3007000]), ("수량 31개, 기본급 240만원으로 바꿔줘", [238700, 2328000]), ("급여는 기본급 190만원으로 하고 견적은 단가 8천원으로", [105600, 1843000])):
            with self.subTest(text=text):
                self.assertEqual(self.after(self.open(QUOTE, PAY, text), *ids), want)

    def test_an_amount_with_no_name_is_asked_about(self):
        talk = self.open(QUOTE, PAY, "40만원으로 해줘")
        self.assertIsNotNone(talk.agent.pending)
        self.assertEqual([talk.values(f"req/{n}").get(x) for n, x in ((1, "invoice.price"), (2, "payroll.base"))], [7000, 2600000])

    def test_a_budget_is_no_unit_price(self):
        talk = self.open(TRIP, QUOTE, "예산은 45만원 이하로")
        self.assertEqual(self.after(talk, "constraint.budget", "invoice.price"), ["45만원", 7000])

    def test_one_request_one_commit_a_branch(self):
        talk = self.open(QUOTE, PAY)
        before = {n: talk.head(f"req/{n}") for n in (1, 2)}
        talk.submit("수량 31개, 기본급 240만원으로 바꿔줘")
        for n in (1, 2):
            body = talk.agent.repo.log(f"req/{n}", n=1)[0][1]
            self.assertIn("Request: req.3", body)
            self.assertEqual(talk.agent.repo.log(f"req/{n}", n=2)[1][0][:7], before[n][:7])

    def test_another_trip(self):
        talk = self.open("대구 출장 계획 짜줘", "부산 출장도 준비해줘")
        self.assertEqual(self.branches(talk), [1, 2])
        self.assertEqual(self.branches(self.open(TRIP, "대구로 바꿔줘")), [1])


class FarAndBack(Case):
    def test_a_line_for_each(self):
        talk = self.open(QUOTE, PAY, "진행 상황 어때?")
        self.assertEqual(talk.said, "- 견적과 청구: 6단계 중 0단계를 마쳤습니다. 다음은 소계입니다.\n- 급여 계산: 6단계 중 0단계를 마쳤습니다. 다음은 시급입니다.")

    def test_the_named_one(self):
        talk = self.open("Quote: 12 units at 7000 won each", "Payslip: base pay 2600000", "how far is the quote?", lang="en")
        self.assertEqual(talk.said, "Quote and invoice: 0 of 6 steps done, subtotal next.")

    def test_brought_back(self):
        talk = self.open(QUOTE, PAY, TRIP, "셋 다 취소해줘", "견적이랑 급여만 다시 살려줘")
        self.assertEqual(self.branches(talk), [1, 2])
        self.assertEqual(self.after(talk, "invoice.total", "payroll.net", "trip.city"), [92400, 2522000, None])

    def test_the_last_stop_without_a_name(self):
        talk = self.open("Quote: 12 units at 7000 won each", "Payslip: base pay 2600000", "keep the payslip and stop the rest", "what did you cancel?", lang="en")
        self.assertIn("Quote", talk.said)
        talk.submit("bring it back")
        self.assertEqual(self.branches(talk), [1, 2])


if __name__ == "__main__":
    unittest.main()
