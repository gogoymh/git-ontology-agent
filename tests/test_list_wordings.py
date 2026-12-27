"""A list that is changed in any wording ends as the same list written that way from the start, for every kind of list."""
import unittest

from goa import i18n

from .list_talk import EN, KO, begin, state


class Wordings(unittest.TestCase):
    maxDiff = 2000

    def held(self, shapes, lang, cases):
        for k, (kind, shape) in enumerate(shapes.items()):
            _, unit, items, step, new = shape
            (a, x), (b, y), (c, z) = items
            base = begin(self, shape, items, lang).packed()
            say = lambda v: unit.format(v)  # noqa: E731
            texts = {}
            for j, (text, to) in enumerate(cases(a, x, b, y, c, z, step, new, say)):
                if (j + k) % 3:   # each kind takes a third of the wordings, and each wording a third of the kinds
                    continue
                want = texts.get(tuple(to)) or texts.setdefault(tuple(to), state(begin(self, shape, to, lang)))
                with self.subTest(kind=kind, said=text):
                    talk = base.again(self)
                    reply = talk.say(text)
                    self.assertEqual(state(talk), want, reply)

    def test_korean(self):
        def cases(a, x, b, y, c, z, d, new, w):
            yield f"{a}, {b}을 각각 {w(x + d)}, {w(y + d)}으로 바꿔줘".replace(f"{b}을", b), [(a, x + d), (b, y + d), (c, z)]
            yield f"{c}만 {w(z + d)}으로 고쳐서 다시 보여줘", [(a, x), (b, y), (c, z + d)]
            yield f"아 {b} {w(d)} 더 늘려줘", [(a, x), (b, y + d), (c, z)]
            yield f"{a} 줄여서 {w(x - d)}", [(a, x - d), (b, y), (c, z)]
            yield f"{b} 빼줘", [(a, x), (c, z)]
            yield f"{new[0]} {w(new[1])}도 추가해줘", [(a, x), (b, y), (c, z), new]
            yield f"{c} 말고 {i18n.josa(new[0], '이었어/였어')}", [(a, x), (b, y), (new[0], z)]
        self.held({k: v for k, v in KO.items() if k not in ("ledger", "series")}, "ko", cases)

    def test_english(self):
        def cases(a, x, b, y, c, z, d, new, w):
            yield f"Change {a} and {c} to {w(x + d)} and {w(z + d)} respectively", [(a, x + d), (b, y), (c, z + d)]
            yield f"I got {b} wrong, it should be {w(y + d)}", [(a, x), (b, y + d), (c, z)]
            yield f"Take {w(d)} off {b}", [(a, x), (b, y - d), (c, z)]
            yield f"Get rid of {b}", [(a, x), (c, z)]
            yield f"I forgot {new[0]} {w(new[1])}", [(a, x), (b, y), (c, z), new]
            yield f"Rename {c} to {new[0]}", [(a, x), (b, y), (new[0], z)]
        self.held({k: v for k, v in EN.items() if k != "ledger"}, "en", cases)

    def test_money_that_comes_in_and_names_that_are_months(self):
        shape = KO["ledger"]
        (a, x), (b, y), (c, z) = shape[2]
        base = begin(self, shape, shape[2], "ko").packed()
        for text, to in ((f"{a}이랑 {b}를 각각 {x + 5}원, {y + 5}원으로 해줘", [(a, x + 5), (b, y + 5), (c, z)]), (f"{c} 5만원 깎아줘", [(a, x), (b, y), (c, z - 50000)])):
            with self.subTest(said=text):
                talk = base.again(self)
                talk.say(text)
                self.assertEqual(state(talk), state(begin(self, shape, to, "ko")))
        shape = KO["series"]   # "4월" is the name of an item and no number
        talk = begin(self, shape, shape[2], "ko")
        talk.say("4월이랑 5월을 각각 210만원, 270만원으로 바꿔줘")
        self.assertEqual(state(talk), state(begin(self, shape, (("4월", 2100000), ("5월", 2700000), ("6월", 2340000)), "ko")))


if __name__ == "__main__":
    unittest.main()
