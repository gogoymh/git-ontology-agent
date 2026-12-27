"""Every input of every spec corrected and taken back: the state ends as if nothing had been said. The specs are shared
out over this module and test_undo_every_other_input, which run side by side."""
import unittest

from tests.spec_talk import NUMBERS, Talk, near, request, skill


class UndoEveryInput(unittest.TestCase):
    PART = 0

    def names(self):
        return list(dict.fromkeys(name for name, _ in NUMBERS))[self.PART::2]

    def test_every_number_of_every_spec(self):
        never = {name: Talk(self, request(name)).values() for name in self.names()}   # with no correction at all
        done = {}
        for i, (name, item) in enumerate(NUMBERS):
            if name not in never:
                continue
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


if __name__ == "__main__":
    unittest.main()
