"""Conversations of many random changes, held against a quote and a payslip kept with plain arithmetic beside them."""
import random
import unittest
from decimal import ROUND_HALF_UP, Decimal

from .spec_talk import Talk


def won(x):
    return int(Decimal(x).quantize(Decimal(1), ROUND_HALF_UP))


def total(q):
    off = won(Decimal(q["qty"] * q["price"]) * q["discount"] / 100)
    net = q["qty"] * q["price"] - off
    return net + won(Decimal(net) * q["vat"] / 100)


class Random(unittest.TestCase):
    def test_a_long_conversation_ends_in_the_right_values(self):
        for seed in (7301, 7302, 7303):
            with self.subTest(seed=seed):
                r = random.Random(seed)
                quote, base = {"qty": 9, "price": 23000, "discount": 0, "vat": 10}, 2500000
                talk = Talk(self, "견적서: 수량 9개, 단가 23000원", "급여 계산: 기본급 250만원")
                before = None
                for turn in range(16):
                    what = r.choice(("qty", "price", "discount", "base", "ask", "both", "undo"))
                    if what == "undo" and before is None:
                        what = "qty"
                    old = (dict(quote), base)
                    if what == "qty":
                        quote["qty"] = r.randint(2, 90)
                        said = r.choice(("수량 {}개로 바꿔줘", "수량을 {}개로 해줘")).format(quote["qty"])
                    elif what == "price":
                        quote["price"] = r.randint(11, 99) * 1000
                        said = r.choice(("단가는 {}원으로 변경해줘", "단가 {}원으로 해줘")).format(quote["price"])
                    elif what == "discount":
                        quote["discount"] = r.randint(1, 30)
                        said = f"견적 할인율 {quote['discount']}%로 바꿔줘"
                    elif what == "base":
                        base = r.randint(210, 480) * 10000
                        said = f"급여 기본급 {base}원으로 바꿔줘"
                    elif what == "both":
                        quote["qty"], base = r.randint(2, 90), r.randint(210, 480) * 10000
                        said = f"견적 수량은 {quote['qty']}개로 하고 급여 기본급은 {base}원으로 해줘"
                    elif what == "ask":
                        said = r.choice(("견적 합계 얼마야?", "실수령액 얼마야?"))
                    else:
                        quote, base = dict(before[0]), before[1]
                        said = "방금 바꾼 거 되돌려줘"
                    talk.say(said)
                    before = old if what in ("qty", "price", "discount", "base") and old != (quote, base) else None
                    got = talk.values()
                    self.assertEqual(({k: got["invoice." + k] for k in quote}, got["payroll.base"]), (quote, base), (turn, said))
                    self.assertEqual(got["invoice.total"], total(quote), (turn, said))
                    self.assertIs(type(got["invoice.total"]), int)


if __name__ == "__main__":
    unittest.main()
