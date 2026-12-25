"""Quotes, expenses, shared bills and schedules made of named items. Expected values are worked out by hand."""
import unittest

from goa import listing, lists
from goa.llm import Offline
from goa.skills import default_skills
from tests.spec_talk import SPECS, Talk, request


class Quotes(unittest.TestCase):
    QUOTE = "견적서: 의자 4개 개당 12만원, 책상 2개 개당 30만원"

    def test_net_and_gross(self):
        talk = Talk(self)
        said = talk.say(self.QUOTE)
        self.assertIn("1,080,000", said)                       # 480,000 + 600,000
        self.assertIn("1,188,000", said)

    def test_only_the_edited_item_is_worked_out_again(self):
        talk = Talk(self, self.QUOTE)
        was = {c.id: (c.value, c.at) for c in talk.agent.repo.read_state("main")}
        talk.say("의자 단가를 10만원으로 바꿔줘")
        now = {c.id: (c.value, c.at) for c in talk.agent.repo.read_state("main")}
        self.assertEqual(now["list1.s2"], was["list1.s2"])     # the desks: same value from the same moment
        self.assertEqual(now["list1.s1"][0], 400000)
        self.assertEqual(now["list1.total"][0], 1100000)

    def test_items_come_and_go(self):
        talk = Talk(self, self.QUOTE, "스탠드 3개 개당 2만원 추가해줘")
        self.assertEqual(talk.values()["list1.net"], 1140000)
        talk.say("책상 빼줘")
        self.assertEqual(talk.values()["list1.net"], 540000)
        talk.say("방금 바꾼 거 되돌려줘")
        self.assertEqual(talk.values()["list1.net"], 1140000)

    def test_an_unclear_price_is_asked_about(self):
        for reply, net in (("개당", 1500000), ("모두 합쳐서", 300000)):
            with self.subTest(reply=reply):
                talk = Talk(self)
                said = talk.say("견적서: 모니터 5대 30만원")
                self.assertRegex(said, "하나당|개당")
                self.assertEqual(talk.values(), {})
                talk.say(reply)
                self.assertEqual(talk.values()["list2.net"], net)      # made by the reply, the second request

    def test_one_item_with_its_own_counter(self):
        for text in ("모니터 5대 개당 30만원 견적 내줘", "견적서: 모니터 5대, 단가 300000원", "견적서: 모니터 5대 개당 30만원"):
            with self.subTest(text=text):
                self.assertEqual(Talk(self, text).values()["list1.total"], 1650000)
        self.assertEqual(Talk(self, "Quote for 5 monitors at 300,000 won each", lang="en").values()["list1.total"], 1650000)

    def test_too_many_items_are_said(self):
        talk = Talk(self)
        said = talk.say("지출 목록: " + ", ".join(f"항목{'가나다라마바사아자차'[i // 10]}{'가나다라마바사아자차'[i % 10]} {i + 1}000원" for i in range(lists.MAX_ITEMS + 5)))
        self.assertIn(str(lists.MAX_ITEMS), said)

    def test_one_item_without_a_name_stays_the_old_quote(self):
        talk = Talk(self, "견적서: 수량 7개, 단가 20000원")
        self.assertEqual(talk.values()["invoice.total"], 154000)

    def test_no_spec_is_taken_for_a_list(self):
        for name in SPECS:
            for lang in ("ko", "en"):
                with self.subTest(spec=name, lang=lang):
                    self.assertFalse(listing.begins(request(name, lang), default_skills(Offline(), lang)))


class Expenses(unittest.TestCase):
    def test_total_and_corrections(self):
        talk = Talk(self, "지출 목록: 점심 12000원, 택시 8500원, 커피 4500원")
        self.assertEqual(talk.values()["list1.total"], 25000)
        talk.say("점심 2천원 줄여줘")
        self.assertEqual(talk.values()["list1.total"], 23000)
        self.assertIn("점심", talk.say("제일 큰 항목이 뭐야?"))

    def test_who_pays_whom(self):
        talk = Talk(self)
        said = talk.say("정산: 지수 24000원, 민호 6000원, 하나 0원 냈어. 똑같이 나눠줘")
        self.assertIn("하나 → 지수 10,000", said)
        self.assertIn("민호 → 지수 4,000", said)


class Schedules(unittest.TestCase):
    PLAN = "일정 짜줘: 기획 3일, 개발 10일, 검수 2일, 2027년 3월 1일 시작"   # a Monday

    def test_each_stage_follows_the_one_before(self):
        got = Talk(self, self.PLAN).values()
        self.assertEqual([got[f"list1.{x}"] for x in ("b1", "e1", "b2", "e2", "b3", "e3")],
                         ["2027-03-01", "2027-03-03", "2027-03-04", "2027-03-13", "2027-03-14", "2027-03-15"])

    def test_weekdays_only(self):
        talk = Talk(self, self.PLAN)
        said = talk.say("평일 기준으로 바꿔줘")
        self.assertEqual(talk.values()["list1.end"], "2027-03-19")   # 15 working days from Monday the 1st
        self.assertIn("공휴일", said)

    def test_a_later_stage_leaves_the_earlier_ones_alone(self):
        talk = Talk(self, self.PLAN)
        was = {c.id: (c.value, c.from_, c.at) for c in talk.agent.repo.read_state("main")}
        talk.say("검수를 5일로 바꿔줘")
        now = {c.id: (c.value, c.from_, c.at) for c in talk.agent.repo.read_state("main")}
        for cid in ("list1.b1", "list1.e1", "list1.b2", "list1.e2"):
            self.assertEqual(now[cid], was[cid])
        self.assertEqual(now["list1.end"][0], "2027-03-18")

    def test_no_start_date_is_asked_for(self):
        talk = Talk(self)
        self.assertIn("시작", talk.say("일정 짜줘: 조사 2일, 집필 4일"))
        talk.say("2027년 5월 3일부터")
        self.assertEqual(talk.values()["list2.end"], "2027-05-08")

    def test_english(self):
        talk = Talk(self, "Schedule: draft 2 days, review 1 week, start March 1, 2027", lang="en")
        self.assertEqual(talk.values()["list1.end"], "2027-03-09")
        self.assertIn("2027-03-09", talk.say("When does it end?"))


class ToDos(unittest.TestCase):
    def test_done_is_a_commit_and_survives_a_restart(self):
        talk = Talk(self, "할 일: 보고서 쓰기, 메일 보내기", "보고서 쓰기 끝났어")
        head = talk.head()
        from goa.agent import Agent
        talk.agent = Agent(talk.path, lang="ko")
        said = talk.say("할 일 보여줘")
        self.assertIn("메일 보내기", said)
        self.assertNotIn("1. 보고서", said)
        self.assertEqual(talk.head(), head)


if __name__ == "__main__":
    unittest.main()
