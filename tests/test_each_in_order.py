"""Two values said with "각각" or "respectively" go to their inputs in order, for every built-in spec."""
import re
import unittest

from .spec_talk import NUMBERS, SPECS, Talk, near, request, skill


class InOrder(unittest.TestCase):
    def test_every_spec(self):
        for k, name in enumerate(sorted(SPECS)):
            items = [i for n, i in NUMBERS if n == name]
            lang = ("ko", "en")[k % 2]
            base = Talk(self, request(name, lang), lang=lang)
            got = base.values()
            items = [i for i in items if type(got.get(i["id"])) in (int, float)]
            if len(items) < 2:
                continue
            first, last = items[-1], items[0]    # the other way round than the work holds them
            want = {i["id"]: near(got[i["id"]], i) for i in (first, last)}
            a, b = (re.sub(r"\s*\([^)]*\)", "", skill(name, lang).label(i["id"])) for i in (first, last))
            x, y = (f"{want[i['id']]:,}" + ("%" if i.get("unit") == "%" else "") for i in (first, last))
            text = f"{a}, {b} 각각 {x}, {y}로 바꿔줘" if lang == "ko" else f"Set the {a} and the {b} to {x} and {y} respectively"
            with self.subTest(spec=name, said=text):
                reply = base.say(text)
                now = base.values()
                self.assertEqual({i: now[i] for i in want}, want, reply)


if __name__ == "__main__":
    unittest.main()
