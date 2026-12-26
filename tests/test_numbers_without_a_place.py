"""A number that was said and could not be placed: no work is settled on a default in its stead."""
import unittest

from .spec_talk import NUMBERS, SPECS, Talk, near


class EveryInput(unittest.TestCase):
    def test_no_work_is_settled_on_a_default(self):
        settled = []
        for name, item in NUMBERS:
            value = near(item["default"], item)
            talk = Talk(self, f"{SPECS[name]['title']['ko']} 계산해줘. 저기 그건 {value} 이라던데")
            if any(c.startswith(name + ".") and v != value for c, v in talk.values().items()) and value not in talk.values().values():
                settled.append(item["id"])
        self.assertEqual(settled, [])

    def test_the_same_works_are_settled_without_the_number(self):
        for name in ("invoice", "loan", "savings"):
            with self.subTest(name=name):
                talk = Talk(self, f"{SPECS[name]['title']['ko']} 계산해줘")
                self.assertTrue(talk.values() or talk.agent.open_tasks())


if __name__ == "__main__":
    unittest.main()
