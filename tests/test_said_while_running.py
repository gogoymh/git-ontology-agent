"""What is said while the work still runs ends the same as what is said after it. Expected values are worked out by hand."""
import re
import unittest

from goa.agent import Agent
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"          # 220,000 with VAT
SPENT = "지출 목록: 숙박 90000원, 주차 6000원"      # 96,000
OPEN = r"끝나지 않|아직|진행 중|짜는 중|정하는 중|still|in progress"
END = 200                    # more steps than any of this work has: it is done
CLOCKS = (END, 0, 1, 3)


class Case(unittest.TestCase):
    def talk(self, clock, *messages, again=False, lang="ko"):
        """(the talk, the reply to each message): `clock` steps are done after every message, and with `again` the
        conversation is closed and opened between them."""
        talk, said = Talk(self, lang=lang), []
        for m in messages:
            said.append(talk.submit(m))
            for _ in range(clock):
                if not talk.agent.open_tasks():
                    break
                talk.agent.tick()
            if again:
                talk.agent = Agent(talk.path, lang=lang)
        self.last = talk.values()
        talk.agent.run()
        self.assertEqual([t.branch for t in talk.agent.open_tasks()], [])
        return talk, said

    def everywhere(self, messages, want, gone=(), lang="ko"):
        for clock in CLOCKS:
            for again in ((False, True) if clock == 1 else (False,)):
                with self.subTest(messages[-1], clock=clock, again=again):
                    talk, said = self.talk(clock, *messages, again=again, lang=lang)
                    got = talk.values()
                    self.assertEqual({k: got.get(k) for k in want}, want, said)
                    self.assertEqual([k for k in got if any(re.search(g, k) for g in gone)], [], said)


class Asked(Case):
    def test_an_unfinished_value_is_said_to_be_one(self):
        for lang, begin, ask, want in (("ko", QUOTE, "총액은?", "220,000"), ("ko", QUOTE, "세금 얼마야?", "20,000"), ("en", "Quote: 8 units at 25,000 won each", "How much is it?", "220,000")):
            with self.subTest(ask):
                _, said = self.talk(0, begin, ask, lang=lang)
                self.assertIn(want, said[1])
                self.assertRegex(said[1], OPEN)
                _, said = self.talk(END, begin, ask, lang=lang)
                self.assertNotRegex(said[1], OPEN)

    def test_a_trip_says_what_is_settled(self):
        talk = Talk(self)
        talk.submit("다음 주 부산 출장 일정 짜줘")
        self.assertRegex(talk.submit("기차값 얼마야?"), OPEN)
        self.assertNotRegex(talk.submit("환율 얼마야?"), r"합계|교통비")
        talk.agent.run()
        self.assertNotRegex(talk.submit("환율 얼마야?"), r"합계 \d|교통비")

    def test_work_called_by_name_begins_no_second_one(self):
        for said in ("견적 내용 정리해서 보여줘", "견적서 영문으로 줘", "견적서 만들어줘", "견적 총액의 10%를 상여금으로 해줘"):
            self.everywhere((QUOTE, said), {"invoice.qty": 8, "invoice.total": 220000}, ["@"])
        self.everywhere((QUOTE, "견적서 새로 만들어줘: 수량 5개, 단가 1000원"), {}, [])
        talk, _ = self.talk(0, QUOTE, "견적서 새로 만들어줘: 수량 5개, 단가 1000원")
        self.assertEqual(sorted(v for k, v in talk.values().items() if k.startswith("invoice.total")), [5500, 220000])


    def test_what_happened_to_some_units_is_no_quantity(self):
        for lang, begin, told in (("ko", QUOTE, "3개 불량 났어"), ("ko", QUOTE, "5개 더 팔았어"), ("en", "Quote: 8 units at 25,000 won each", "3 units were defective")):
            self.everywhere((begin, told), {"invoice.qty": 8, "invoice.total": 220000}, lang=lang)

    def test_a_discount_someone_asks_for_is_taken_up(self):
        self.everywhere((QUOTE, "거래처가 5% 깎아달라는데", "그렇게 해줘"), {"invoice.discount": 5, "invoice.total": 209000})

    def test_a_stage_is_made_longer(self):
        self.everywhere(("Schedule: research 3 days, build 10 days, test 2 days, start 2027-03-01", "make build 12 days"), {"list1.end": "2027-03-17"}, lang="en")

    def test_a_plan_of_stopped_work_is_not_called_the_same(self):
        _, said = self.talk(1, QUOTE, "A안으로 저장해줘", "견적 취소해줘", "A안으로 돌아가줘")
        self.assertIn("‘견적 다시 살려줘’", said[3])

    def test_facts_and_to_dos_are_kept_beside_running_work(self):
        self.everywhere((QUOTE, "회의 결정사항: 출시일은 5월 2일, 담당자는 민수"), {"fact.2x2": "민수", "invoice.total": 220000})
        self.everywhere(("할 일: 전화하기, 메일 보내기", QUOTE, "청소도 추가해줘"), {"todo.3_1": "청소", "invoice.total": 220000})


class Lists(Case):
    def test_one_item_goes_and_the_list_goes_on(self):
        self.everywhere((SPENT, "주차 취소해줘"), {"list1.items": "숙박", "list1.total": 90000})
        self.everywhere((SPENT, "주차는 환불받았어"), {"list1.total": 90000})
        self.everywhere(("Expenses: hotel 90000, parking 6000", "cancel the parking"), {"list1.items": "hotel", "list1.total": 90000}, lang="en")
        self.everywhere(("Expenses: hotel 90000, parking 6000", "I got the parking refunded"), {"list1.total": 90000}, lang="en")
        self.everywhere((SPENT, "주차 이름을 택시로 바꿔줘", "택시 7000원으로 바꿔줘"), {"list1.items": "숙박, 택시", "list1.total": 97000})

    def test_one_sentence_changes_two_pieces(self):
        self.everywhere((SPENT, QUOTE, "지출에 간식 3000 추가하고 견적은 수량 10개로 해줘"), {"list1.total": 99000, "invoice.total": 275000}, ["@"])


class Plans(Case):
    def test_saved_compared_and_gone_back_to(self):
        for clock in CLOCKS:
            with self.subTest(clock=clock):
                talk, said = self.talk(clock, QUOTE, "A안으로 저장해줘", "수량 12개로 바꿔줘", "A안과 지금 비교해줘", "A안으로 돌아가줘")
                self.assertIn("220,000", said[3])
                self.assertIn("330,000", said[3])
                self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.total"]), (8, 220000))

    def test_as_many_as_were_said_are_taken_back_and_done_again(self):
        change = (QUOTE, "수량 10개로 바꿔줘", "단가 30000원으로 바꿔줘", "할인 10%로 바꿔줘", "최근 정정 2개 되돌려줘")
        self.everywhere(change, {"invoice.qty": 10, "invoice.price": 25000, "invoice.discount": 0, "invoice.total": 275000})
        self.everywhere((*change, "다시 적용해줘"), {"invoice.price": 30000, "invoice.discount": 10, "invoice.total": 297000})


class Together(Case):
    def test_the_sum_of_the_two_there_are(self):
        for clock in CLOCKS:
            _, said = self.talk(clock, "Payroll: base pay 3,000,000 won", "Quote: 8 units at 25,000 won each", "Add up the two totals", lang="en")
            self.assertIn("3,130,000", said[2])     # 2,910,000 + 220,000

    def test_every_supposed_value_is_taken_over(self):
        self.everywhere((QUOTE, "수량이 10개면?", "거기에 10% 할인하면?", "둘 다 해줘"), {"invoice.qty": 10, "invoice.discount": 10, "invoice.total": 247500})

    def test_a_link_between_two_that_run(self):
        put = (SPENT, QUOTE, "견적 합계를 지출 목록에 넣어줘")
        self.everywhere(put, {"list1.total": 316000, "invoice.total": 220000})
        self.everywhere((*put, "견적 수량을 12개로 바꿔줘"), {"list1.total": 426000})
        self.everywhere((QUOTE, SPENT, "견적 단가를 지출 합계로 해줘"), {"invoice.price": 96000, "invoice.total": 844800})
        self.everywhere((*put, "견적 단가를 지출 합계로 해줘"), {"list1.total": 316000, "invoice.price": 25000})   # a circle

    def test_a_stopped_source_is_told_and_the_rest_is_done(self):
        for clock in (0, 1):
            talk = Talk(self)
            for m in (SPENT, QUOTE, "견적 합계를 지출 목록에 넣어줘"):
                talk.submit(m)
                [talk.agent.tick() for _ in range(clock)]
            talk.agent = Agent(talk.path, lang="ko")   # what it waits for is in Git
            talk.submit("견적 취소해줘")
            said = " ".join(a.text for a in talk.agent.run())
            self.assertRegex(said, "멈춰서 연결하지 않고")
            self.assertEqual((talk.values()["list1.items"], talk.values()["list1.total"]), ("숙박, 주차", 96000))
            self.assertEqual(talk.agent.open_tasks(), [])

    def test_a_trip_that_runs(self):
        for clock in CLOCKS:
            with self.subTest(clock=clock):
                talk, said = self.talk(clock, "다음 주 부산 출장 일정 짜줘", SPENT, "출장 합계를 지출에 넣어줘", "지출 합계 얼마야?")
                trip = int(re.sub(r"\D", "", re.search(r"합계 ([\d,]+)만원", talk.say("출장 총 얼마야?")).group(1))) * 10000
                self.assertEqual(talk.values()["list2.total"], 96000 + trip)
                self.assertNotIn(" 96,000", said[3])   # no part of it is said to be the whole


if __name__ == "__main__":
    unittest.main()
