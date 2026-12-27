"""A what-if about every input of every spec, answered from its values and never changing them."""
import unittest

from tests.spec_talk import NUMBERS, Talk, near, request, says, skill


class WhatIfEveryInput(unittest.TestCase):
    def test_every_number_of_every_spec(self):
        """A what-if gives what the same correction would really come to, and leaves the state as it was."""
        for i, (name, item) in enumerate(NUMBERS):
            open_ = i % 2 == 0  # open work and finished work in turn
            with self.subTest(input=item["id"], open=open_):
                s = skill(name)
                label = s.label(item["id"])
                asked = Talk(self)
                asked.agent.submit(request(name))
                if not open_:
                    asked.agent.run()
                ref = "req/1" if open_ else "main"
                head = asked.head(ref)
                value = near(asked.values(ref)[item["id"]], item)
                told = asked.submit(f"만약 {label} 값이 {value}이면 결과가 어떻게 돼?")
                self.assertEqual(asked.head(ref), head)
                asked.agent.run()
                before = asked.values()
                self.assertIn("그대로", told)
                asked.say(f"{label} 값을 {value}로 바꿔줘")
                real = asked.values()
                self.assertEqual(real[item["id"]], value)
                moved = [real[c] for c in s.work if real[c] != before[c]]
                self.assertTrue(not moved or any(says(v, told) for v in moved), told)


if __name__ == "__main__":
    unittest.main()
