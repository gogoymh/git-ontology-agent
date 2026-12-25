"""What an input has to be for a result to be what is asked: "합계를 50만원으로 맞추려면 단가가 얼마여야 해?".

`Curve` computes a result of a spec for one value of an input at a time, in memory, and remembers it. The number of values
tried has a cap, so a question costs a bounded time however wide the range of the input is. Nothing is stored."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from . import inquiry, log
from .ontology import CONFIRMED, Claim, State, same_value
from .specskill import SpecSkill

_log = log.get("seek")

MAX_TRIALS = 1200      # values of the input one question may compute
WINDOW = 200           # whole steps looked at one by one around the value there is, when the result goes up and down


class TooMany(Exception):
    """The cap on the values tried was reached."""


class Curve:
    """The result `out` as the input `cid` moves over its range; steps are whole, hundredths where the input has them."""

    def __init__(self, skill: SpecSkill, base: State, cid: str, out: str):
        self.skill, self.base, self.cid, self.out = skill, base, cid, out
        self.item = skill._items[cid]
        self.now = base.get(cid).value if base.get(cid) is not None else self.item.get("default")
        self.scale = 100 if cid in skill._percents or isinstance(self.now, float) else 1
        self.low = int(round(self.item.get("min", 0) * self.scale))
        self.high = int(round(self.item.get("max", 10 ** 15) * self.scale))
        self.days = isinstance(getattr(base.get(out), "value", None), str)   # a day: it can be compared with a limit, not counted with
        self.seen: Dict[int, Optional[float]] = {}

    def at(self, k: int) -> Any:
        return k / self.scale if k % self.scale else k // self.scale

    def result(self, k: int) -> Optional[float]:
        if k not in self.seen:
            if len(self.seen) >= MAX_TRIALS:
                raise TooMany()
            trial = inquiry._suppose(self.skill, self.base, [Claim(self.cid, self.item["type"], self.at(k), "probe", label=self.skill.label(self.cid))])
            c = trial.get(self.out)
            self.seen[k] = c.value if c is not None and c.status == CONFIRMED and (inquiry._number(c.value) or self.days) else None
        return self.seen[k]

    def points(self) -> List[int]:
        """Points over the whole range that give a result, close together near its start and around the value there is."""
        low, high = self.low, self.high
        ks = {low, high, *(low + 10 ** e for e in range(18) if low + 10 ** e < high), *(low + (high - low) * i // 8 for i in range(1, 8))}
        if inquiry._number(self.now):
            ks |= {k for k in (int(self.now * self.scale * f) for f in (0.5, 0.9, 1, 1.1, 1.5, 2, 3)) if low <= k <= high}
        return [k for k in sorted(ks) if self.result(k) is not None]

    def moves(self, ks: List[int]) -> Tuple[bool, bool]:
        """(whether it goes up somewhere, whether it goes down somewhere) over `ks`."""
        steps = [self.seen[b] - self.seen[a] for a, b in zip(ks, ks[1:])]  # type: ignore[operator]
        return any(s > 0 for s in steps), any(s < 0 for s in steps)

    def edge(self, good: int, bad: int, ok: Callable[[Optional[float]], bool]) -> Tuple[int, int]:
        """The last step from `good` towards `bad` that is `ok`, and the one after it."""
        while abs(good - bad) > 1:
            mid = (good + bad) // 2
            if ok(self.result(mid)):
                good = mid
            else:
                bad = mid
        return good, bad

    def equal(self, goal: Any) -> Tuple[List[Tuple[int, int]], Optional[int]]:
        """(the spans of steps whose result is `goal`, the step whose result is nearest when there is none)."""
        ks = self.points()
        if not ks:
            return [], None
        up, down = self.moves(ks)
        spans, near = self._meets(ks, goal) if not (up and down) else ([], None)
        if not spans:  # it goes up and down, over the whole range or by a rounding from step to step
            try:
                start = int(self.now * self.scale) if inquiry._number(self.now) else self.low
                for k in [*range(max(self.low, start - WINDOW), min(self.high, start + WINDOW) + 1), *range(self.low, min(self.high, self.low + WINDOW) + 1)]:
                    self.result(k)
            except TooMany:
                pass
            spans, near = self._meets([k for k in sorted(self.seen) if self.seen[k] is not None], goal)
        _log.info("%s for %s = %s: %s after %d computations", self.cid, self.out, goal, spans[:5] or near, len(self.seen))
        return spans, near

    def _meets(self, ks: List[int], goal: Any) -> Tuple[List[Tuple[int, int]], Optional[int]]:
        for a, b in zip(ks, ks[1:]):  # where it passes the goal between two points
            fa, fb = self.seen[a], self.seen[b]
            if b - a > 1 and fa is not None and fb is not None and not (same_value(fa, goal) and same_value(fb, goal)) and (fa - goal) * (fb - goal) <= 0:
                rises = fb > fa
                try:
                    if not same_value(fa, goal):
                        self.edge(a, b, lambda v: v is not None and (v < goal if rises else v > goal) and not same_value(v, goal))
                    if not same_value(fb, goal):
                        self.edge(b, a, lambda v: v is not None and (v > goal if rises else v < goal) and not same_value(v, goal))
                except TooMany:
                    break
        hits = [k for k in sorted(self.seen) if self.seen[k] is not None and same_value(self.seen[k], goal)]
        spans: List[Tuple[int, int]] = []
        for k in hits:
            if spans and (k == spans[-1][1] + 1 or all(self._is(goal, m) for m in {(spans[-1][1] + k) // 2, spans[-1][1] + 1, k - 1})):
                spans[-1] = (spans[-1][0], k)
            else:
                spans.append((k, k))
        near = None if spans else min((k for k in self.seen if self.seen[k] is not None), key=lambda k: (abs(self.seen[k] - goal), k), default=None)  # type: ignore[operator]
        return spans, near

    def _is(self, goal: Any, k: int) -> bool:
        try:
            v = self.result(k)
        except TooMany:
            return False
        return v is not None and same_value(v, goal)


__all__ = ["Curve", "MAX_TRIALS", "TooMany"]
