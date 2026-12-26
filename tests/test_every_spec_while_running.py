"""A result asked for, and a value changed, while each built-in piece of work still runs: the same as when it is done."""
import re
import unittest

from tests.spec_talk import SPECS, Talk, near, request, skill


class EverySpec(unittest.TestCase):
    """Every built-in piece of work: a new one is covered without touching this."""

    def test_a_result_asked_for_and_a_value_changed(self):
        for name, spec in SPECS.items():
            item = next((i for i in spec["inputs"] if i["parse"] == "number" and "default" in i and not i.get("convert")), None)
            made = skill(name)
            with self.subTest(name):
                done = Talk(self, request(name))
                results = [c for c in made.produces if type(done.values().get(c)) in (int, float)]
                if not results:
                    continue
                ask = f"{made.label(results[-1])} 얼마야?"
                figures = lambda t: set(re.findall(r"\d[\d,]*(?:\.\d+)?", t))  # noqa: E731
                late = done.submit(ask)
                early = Talk(self)
                early.submit(request(name))
                early.agent.tick()
                task = early.agent.open_tasks()
                head = early.head(task[0].branch) if task else early.head()
                self.assertLessEqual(figures(late), figures(early.submit(ask)), ask)
                self.assertEqual(early.head(task[0].branch) if task else early.head(), head)   # a question stores nothing
                if item is None:
                    early.agent.run()
                else:
                    change = f"{made.label(item['id'])} {near(done.values()[item['id']], item)}{'%' if item.get('unit') == '%' else ''}로 바꿔줘"
                    done.say(change)
                    early.say(change)
                self.assertEqual(early.values(), done.values())


if __name__ == "__main__":
    unittest.main()
