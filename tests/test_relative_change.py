"""Changes said against the value there is, taking the last one back, and Korean number words."""
import unittest

from goa.agent import Agent
from goa.numerals import find
from goa.ontology import State
from tests.spec_talk import NUMBERS, SPECS, Talk, near, request, skill

QUOTE = "견적서: 수량 20개, 단가 15000원"
LOAN = "대출 상환 계산: 대출금 3억원, 금리 4%, 30년"


class ReadingTest(unittest.TestCase):
    def test_every_number_of_every_spec(self):
        """Never a wrong value: right, or refused with the value as it was."""
        kept = 0
        for name, item in NUMBERS:
            s, cid = skill(name), item["id"]
            state = State(s.interpret(request(name), "req.1", State(), 1))
            v, label = state.get(cid).value, s.label(cid)
            for text, want in ((f"{label} 값을 1 늘려줘", v + 1), (f"{label} 값을 1 줄여줘", v - 1),
                               (f"{label} 값을 10% 올려줘", v * 1.1), (f"{label} 값을 {near(v, item)}로 늘려줘", near(v, item))):
                with self.subTest(text=text, value=v):
                    got = {c.id: c.value for c in s.interpret(text, "probe", state, 0)}
                    if not item.get("min", -1e18) <= want <= item.get("max", 1e15) or cid not in got:
                        self.assertEqual(got, {})
                        self.assertTrue(s.refused(text, state))
                        kept += 1
                    else:
                        self.assertAlmostEqual(got[cid], want, delta=1 if v >= 10 and "%" in text else 1e-6)
                        self.assertEqual(list(got), [cid])
        self.assertLessEqual(kept, len(NUMBERS) * 4 // 10)

    def test_ways_to_say_it(self):
        s = skill("invoice")
        state = State(s.interpret(QUOTE, "req.1", State(), 1))
        for text, cid, want in (
                ("10개 늘려줘", "qty", 30), ("10개로 늘려줘", "qty", 10), ("수량 10개 더", "qty", 30),
                ("수량을 두 배로 해줘", "qty", 40), ("단가를 절반으로 줄여줘", "price", 7500), ("단가를 천원 올려줘", "price", 16000),
                ("할인율 5%p 올려줘", "discount", 5), ("double the quantity", "qty", 40), ("add 10 units", "qty", 30),
                ("raise the unit price by 10%", "price", 16500), ("Increase the quantity to 5", "qty", 5),
                ("10 more units", "qty", 30), ("cut the unit price in half", "price", 7500),
                ("make it 10 units or less", "qty", 10)):
            with self.subTest(text=text):
                self.assertEqual({c.id: c.value for c in s.interpret(text, "probe", state, 0)}, {f"invoice.{cid}": want})

    def test_out_of_range_and_unclear(self):
        talk = Talk(self, QUOTE)
        before = talk.values()
        self.assertIn("0 이상", talk.say("수량 30개 줄여줘"))
        self.assertIn("어느 항목", talk.say("10% 올려줘"))
        self.assertEqual(talk.values(), before)


class PercentOfPercentTest(unittest.TestCase):
    def test_asked_and_answered(self):
        for reply, rate in (("비율", 4.4), ("%p로 해줘", 14)):
            with self.subTest(reply=reply):
                talk = Talk(self, LOAN)
                told = talk.say("금리를 10% 올려줘")
                self.assertIn("4.4%", told)
                self.assertIn("14%", told)
                self.assertEqual(talk.values()["loan.rate"], 4)
                talk.say(reply)
                self.assertEqual(talk.values()["loan.rate"], rate)

    def test_the_question_survives_a_restart(self):
        talk = Talk(self, LOAN, "금리를 10% 올려줘")
        talk.agent = Agent(talk.path, lang="ko")
        self.assertTrue(talk.agent.pending)
        talk.say("비율")
        self.assertEqual(talk.values()["loan.rate"], 4.4)
        self.assertFalse(Agent(talk.path, lang="ko").pending)

    def test_another_message_drops_it(self):
        talk = Talk(self, LOAN, "금리를 10% 올려줘", "상환 기간을 20년으로 바꿔줘")
        self.assertEqual((talk.values()["loan.rate"], talk.values()["loan.years"]), (4, 20))
        self.assertFalse(talk.agent.pending)


class UndoTest(unittest.TestCase):
    def test_every_number_of_every_spec(self):
        never = {name: Talk(self, request(name)).values() for name in dict.fromkeys(name for name, _ in NUMBERS)}   # with no correction at all
        done = {}
        for i, (name, item) in enumerate(NUMBERS):
            open_ = i % 2 == 0
            with self.subTest(input=item["id"], open=open_):
                talk = None if open_ else done.get(name)
                if talk is None:
                    talk = Talk(self)
                    talk.agent.submit(request(name))
                if not open_:
                    talk.agent.run()
                    done[name] = talk   # taken back, a correction leaves the work as it was: the next input is corrected there
                ref = "req/1" if open_ else "main"
                before = talk.values(ref)
                value = near(before[item["id"]], item)
                talk.agent.submit(f"{skill(name).label(item['id'])} 값을 {value}로 바꿔줘")
                if not open_:
                    talk.agent.run()
                self.assertEqual(talk.values(ref)[item["id"]], value)
                talk.say("방금 바꾼 거 되돌려줘")
                self.assertEqual(talk.values(), never[name])

    def test_one_correction_at_a_time_and_history_stays(self):
        talk = Talk(self, QUOTE, "수량을 30개로 바꿔줘", "단가를 2만원으로 바꿔줘")
        seen = []
        for _ in range(3):
            told = talk.say("되돌려줘")
            seen.append((talk.values()["invoice.qty"], talk.values()["invoice.price"]))
        self.assertEqual(seen, [(30, 15000), (20, 15000), (20, 15000)])
        self.assertIn("되돌릴 정정이 없습니다", told)
        log = "\n".join(body for _, body in talk.agent.repo.log("main", n=200))
        for line in ("invoice.qty: correct (20 → 30)", "invoice.qty: correct (30 → 20)", "Undoes: req.2", "Undoes: req.3"):
            self.assertIn(line, log)

    def test_a_named_input(self):
        talk = Talk(self, QUOTE, "수량을 30개로 바꿔줘", "단가를 2만원으로 바꿔줘", "수량 바꾼 거 되돌려줘")
        self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.price"]), (20, 20000))

    def test_work_started_again_is_not_undone(self):
        talk = Talk(self, QUOTE, "수량을 30개로 바꿔줘", "새 견적서: 수량 5개, 단가 1000원")
        self.assertIn("되돌릴 정정이 없습니다", talk.say("방금 바꾼 거 되돌려줘"))
        self.assertEqual(talk.values()["invoice.qty"], 5)


class NumeralTest(unittest.TestCase):
    def test_words(self):
        for text, want in (("수량 스무 개, 단가 만오천원", [20, 15000]), ("일억 오천만원", [150000000]), ("1억 오천만원", [50000000]),
                           ("백스무 명", [120]), ("십이개월", [12]), ("열두 개", [12]), ("구천구백 원", [9900]),
                           ("수십 명", [None]), ("몇백 개", [None]), ("한 번 더", []), ("만일 개수가 30이면", []), ("이번 주 일정", []),
                           ("다음 주에", []), ("이천으로 이사", []), ("이 일은 이 명", [])):
            with self.subTest(text=text):
                self.assertEqual([w.value for w in find(text)], want)

    def test_in_a_request(self):
        self.assertEqual(Talk(self, "견적서: 수량 스무 개, 단가 만오천원").values()["invoice.total"], 330000)
        self.assertEqual(Talk(self, "대출 상환 계산: 1억 오천만원, 금리 4%, 30년").values()["loan.amount"], 150000000)

    def test_said_but_unreadable_is_not_a_default(self):
        talk = Talk(self)
        told = talk.say("견적서: 수량 수십 개, 단가 15000원")
        self.assertIn("수십", told)
        self.assertNotIn("invoice.total", talk.values())


class DefaultsTest(unittest.TestCase):
    def test_every_spec_tells_its_defaults_in_korean(self):
        for name, spec in SPECS.items():
            with self.subTest(spec=name):
                s = skill(name)
                word = next(t for t in spec["triggers"] if not t.isascii())
                talk = Talk(self)
                told = talk.say(f"{word} 업무 처리해줘")
                self.assertIn("기본값", told)
                for item in spec["inputs"]:
                    if item["id"] in talk.values() and not s._read(item, word):
                        self.assertIn(s.label(item["id"]), told)
                self.assertNotRegex(told, r"[a-z]{3,} [a-z]{3,}")

    def test_not_said_when_all_is_set(self):
        self.assertNotIn("기본값", Talk(self).say("견적서: 수량 20개, 단가 15000원, 할인율 5%, 부가세율 10%"))


if __name__ == "__main__":
    unittest.main()
