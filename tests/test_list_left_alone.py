"""What a list does not store: a value that cannot be told, one that counts something else, and what is no change at all."""
import unittest

from goa import entries, lists, relative
from goa.agent import Agent

from .list_talk import EN, KO, begin, state
from .spec_talk import SPECS, Talk


class LeftAlone(unittest.TestCase):
    def same(self, shape, lang, rows):
        base = begin(self, shape, shape[2], lang).packed()
        was = state(base)
        for text, said in rows:
            with self.subTest(said=text):
                talk = base.again(self)
                self.assertRegex(talk.say(text), said)
                self.assertEqual(state(talk), was)

    def test_korean(self):
        self.same(KO["spent"], "ko", (
            ("숙박, 연료, 간식을 각각 1만원, 2만원으로 해줘", "이름은 3개인데 값은 2개"), ("숙박이랑 연료를 각각 5만원으로 해줘", "이름은 2개인데 값은 1개"),
            ("연료 올려서 3만원", "올릴 수 없습니다"), ("간식 만원 빼줘", "그만큼 뺄 수 없습니다"), ("연료 2시간 걸렸어", "바꾼 것은 없습니다"), ("연료 10리터 줄여줘", "바꾼 것은 없습니다"),
            ("숙박 빼지 마", "."), ("연료 3만원으로 바꿀까 고민이야", "."), ("간식 값이 올랐으면 좋겠다", "."), ("숙박 10만원이면 비싼가?", ".")))

    def test_english(self):
        self.same(EN["spent"], "en", (
            ("Set hotel, petrol and snacks to 1,000 and 2,000", "3 names and 2 values"), ("Raise petrol to 30,000", "no raise"), ("Take 90,000 off snacks", "can't come off"),
            ("Petrol took 2 hours", "nothing was changed"), ("Change petrol to $50", "nothing was changed"), ("My friend paid 5,000 for petrol", "someone else"), ("Don't remove hotel", "."), ("Also remind me at 3", ".")))

    def test_only_the_list_that_is_named_changes(self):
        talk = Talk(self, "지출 목록: 숙박 90000원, 연료 40000원", "재고 표: 볼트 40개, 너트 25개")
        before = talk.values()
        talk.say("연료랑 숙박을 각각 41,000원, 95,000원으로 고쳐줘")
        after = talk.values()
        self.assertEqual({k for k in after if after[k] != before.get(k) and "#" not in k}, {"list1.a1", "list1.a2", "list1.total"})
        self.assertEqual((after["list1.a1"], after["list1.a2"], after["list1.total"]), (95000, 41000, 136000))

    def test_a_change_while_the_list_is_being_worked_out(self):
        talk = Talk(self, lang="ko")
        talk.submit("일정 짜줘: 조사 4일, 집필 8일, 교정 3일, 시작일 2027-05-03")
        talk.agent.tick()
        talk.say("집필 이틀 더 줘")
        self.assertEqual((talk.values()["list1.d2"], talk.values()["list1.end"]), (10, "2027-05-19"))

    def test_a_ledger_may_hold_what_a_payslip_is_called_by(self):
        """Every name that begins other work, in a list called a ledger and in one that is not."""
        known = [str(w) for s in SPECS.values() for w in s["triggers"] if len(str(w)) > 1 and str(w).isalpha()] + ["월급", "급여", "연봉"]
        for name in known:
            got = lists.read(f"가계부: 수입 3000000원, 월세 500000원, {name} 400000원", known)
            self.assertTrue(got is None or got.kind == "ledger", name)
        self.assertEqual(lists.read("가계부: 월급 3000000원, 월세 500000원", known).kind, "ledger")
        for text in ("급여 계산: 월급 3000000원, 식대 200000원", "퇴직금 계산: 월급 3000000원, 근속 5년"):
            got = lists.read(text, known)
            self.assertTrue(got is None or got.kind != "ledger", text)


class Said(unittest.TestCase):
    """By how much, or to how much: told apart in one place."""

    def test_by_and_to(self):
        x, n = "\ue100", "\ue280"
        for text, op, way in ((f"{x} {n} 올려줘", "up", "up"), (f"{x} 올려서 {n}", "to", "up"), (f"{x} {n}까지 늘려줘", "to", "up"), (f"{x} {n}으로 줄여줘", "to", "down"), (f"{x}에서 {n} 빼줘", "down", "down"), (f"{x} {n}만 더", "up", "up"),
                              (f"reduce {x} to {n}", "to", "down"), (f"take {n} off {x}", "down", "down"), (f"add {n} to {x}", "up", "up"), (f"{x} {n} more", "up", "up")):
            with self.subTest(said=text):
                got = relative.said(text)
                self.assertEqual((got.op, got.way), (op, way))
        self.assertIsNone(relative.said(f"{x} {n}으로 바꿔줘"))

    def test_long_messages_are_not_read(self):
        agent = Agent(begin(self, KO["spent"], KO["spent"][2], "ko").path, lang="ko")
        self.assertIsNone(entries.read(agent, "숙박 5원 " * 4000))


if __name__ == "__main__":
    unittest.main()
