"""Two pieces of the same kind of work are read and corrected each on its own."""
import subprocess
import unittest

from goa.agent import Agent
from tests.spec_talk import NUMBERS, SPECS, Talk, near, request, skill

FIRST, SECOND = "견적서: 수량 20개, 단가 15000원", "새 견적서: 수량 10개, 단가 15000원"


class EverySpec(unittest.TestCase):
    def test_a_correction_of_the_first_leaves_the_last(self):
        for name in SPECS:
            items = [i for n, i in NUMBERS if n == name]
            if not items:
                continue
            item, s = items[0], skill(name)
            title = SPECS[name]["title"]["ko"]
            with self.subTest(spec=name):
                ask = request(name)
                talk = Talk(self, ask, "새 " + ask)
                before = talk.values()
                new = near(before[item["id"]], item)
                talk.say(f"첫 번째 {title}의 {s.label(item['id'])} 값을 {new}로 바꿔줘")
                after = talk.values()
                self.assertEqual(after[item["id"] + "@1"], new)
                self.assertEqual({k: v for k, v in after.items() if "@" not in k and "#" not in k},
                                 {k: v for k, v in before.items() if "@" not in k and "#" not in k})


class Quotes(unittest.TestCase):
    def totals(self, talk):
        v = talk.values()
        return v["invoice.total@1"], v["invoice.total"]

    def test_finished_ones(self):
        talk = Talk(self, FIRST, SECOND)
        self.assertEqual(self.totals(talk), (330000, 165000))
        self.assertIn("330,000", talk.say("첫 번째 견적서 합계가 얼마야?"))
        self.assertIn("165,000", talk.say("두 번째 견적서 합계가 얼마야?"))
        self.assertIn("495,000", talk.say("두 견적서 합계를 더하면 얼마야?"))
        talk.say("첫 번째 견적서 수량을 30으로 바꿔줘")
        self.assertEqual(self.totals(talk), (495000, 165000))
        talk.say("수량을 12개로 바꿔줘")  # no order said: the last one
        self.assertEqual(self.totals(talk), (495000, 198000))
        self.assertIn("693,000", talk.say("두 견적서 합계를 더하면 얼마야?"))

    def test_only_what_depends_on_it_is_worked_out_again(self):
        talk = Talk(self, FIRST, SECOND)
        a = talk.agent
        a.submit("첫 번째 견적서 할인율을 10%로 바꿔줘")
        state = a.repo.read_state(a.open_tasks()[0].branch)
        waiting = {c.id for c in state if c.status == "invalid"}
        self.assertEqual(waiting, {f"invoice.{x}@1" for x in ("discount_amount", "net", "tax", "total", "summary")})

    def test_open_side_by_side(self):
        talk = Talk(self)
        talk.submit(FIRST)
        talk.submit(SECOND)
        self.assertEqual(len(talk.agent.open_tasks()), 2)
        self.assertIn("10", talk.submit("두 번째 견적서 수량은 얼마야?"))
        self.assertIn("330,000", talk.submit("첫 번째 견적서 합계는?"))
        talk.submit("첫 번째 견적서 수량을 30으로 바꿔줘")
        talk.agent.run()
        self.assertEqual(self.totals(talk), (495000, 165000))

    def test_after_a_restart(self):
        talk = Talk(self, FIRST, SECOND)
        talk.agent.submit("첫 번째 견적서 수량을 30으로 바꿔줘")
        talk.agent = Agent(talk.path, lang="ko")
        talk.agent.run()
        self.assertEqual(self.totals(talk), (495000, 165000))
        self.assertIn("495,000", talk.say("첫 번째 견적서 합계가 얼마야?"))

    def test_a_number_there_is_none_of(self):
        talk = Talk(self, FIRST, SECOND)
        head = talk.head()
        self.assertIn("2건", talk.say("세 번째 견적서 수량을 30으로 바꿔줘"))
        self.assertEqual(talk.head(), head)

    def test_a_conversation_from_before_there_was_a_shelf(self):
        """main as an older version left it: the last piece only, the first one in its history."""
        talk = Talk(self, FIRST, SECOND)
        repo = talk.agent.repo
        state = repo.read_state("main")
        for cid in [c for c in state.claims if "@" in c]:
            del state.claims[cid]
        repo.commit_state("main", state, "as before", {})
        talk.agent = Agent(talk.path, lang="ko")
        self.assertIn("330,000", talk.say("첫 번째 견적서 합계가 얼마야?"))
        talk.say("첫 번째 견적서 수량을 30으로 바꿔줘")
        self.assertEqual(self.totals(talk), (495000, 165000))
        self.assertEqual(subprocess.run(["git", "-C", talk.path, "fsck", "--strict"], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
