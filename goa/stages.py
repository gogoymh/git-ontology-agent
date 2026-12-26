"""The days of a schedule, as claims: when each stage begins and ends, and the day the whole of it is done.

A stage begins the day after the stages before it are done (`list1.b2` leans on `list1.e1`), so a change moves only what
comes after it. `list1.lag2` puts days before a stage, `list1.with2` names the stage it begins together with, and
`list1.finish` is the day to be done by: the first day is worked out from it, back to front, the last day counted.
`list1.rest` holds the holidays the user named: days no stage is worked on, passed over like a weekend."""
from __future__ import annotations

import datetime
from typing import Any, Callable, Collection, Dict, List, Sequence, Tuple

from . import log
from .ontology import ASSUMPTION, CONSTRAINT, DECISION, FINDING, State
from .specskill import EXTRA, CalcError

_log = log.get("stages")
WEEKDAYS = ("weekdays", "평일")
MAX_LAG = 3650
NONE = ("없음", "none")      # a condition taken away


def holidays(value: Any) -> Tuple[str, ...]:
    """The days off a schedule holds ("2027-01-11, 2027-01-14"), as ISO dates in order."""
    return tuple(x for x in str(value or "").split(", ") if x and x not in NONE)


def go_on(start: datetime.date, n: int, weekdays: bool, off: Collection[str] = ()) -> datetime.date:
    """The day `n` days on from `start`; on weekdays a weekend is passed over, and never the day it lands on. A day in `off`
    is passed over whatever is counted."""
    if off:
        rests = lambda d: weekdays and d.weekday() > 4 or d.isoformat() in off  # noqa: E731
        while n < 0:
            start -= datetime.timedelta(1)
            n += not rests(start)
        while True:
            while rests(start):
                start += datetime.timedelta(1)
            # without a holiday on the way the plain count is right; each one met is one day more
            end = go_on(start, n, weekdays)
            met = [x for x in off if start.isoformat() <= x <= end.isoformat() and not (weekdays and datetime.date.fromisoformat(x).weekday() > 4)]
            if not met:
                return end
            first = datetime.date.fromisoformat(min(met))
            n -= count(start, first, weekdays) - 1
            start = first + datetime.timedelta(1)
    if not weekdays:
        return start + datetime.timedelta(n)
    while start.weekday() > 4:
        start += datetime.timedelta(1)
    weeks, left = divmod(n, 5)
    start += datetime.timedelta(7 * weeks)
    while left:
        start += datetime.timedelta(1)
        left -= start.weekday() < 5
    return start


def count(a: datetime.date, b: datetime.date, weekdays: bool, off: Collection[str] = ()) -> int:
    """The days from `a` to `b`, both counted, without the days in `off`."""
    n = (b - a).days + 1
    gone = sum(a <= d <= b and not (weekdays and d.weekday() > 4) for d in map(datetime.date.fromisoformat, off))
    if not weekdays or n <= 0:
        return max(n - gone, 0)
    weeks, rest = divmod(n, 7)
    return weeks * 5 + sum((a + datetime.timedelta(k)).weekday() < 5 for k in range(rest)) - gone


def _day(val: Any, lang: str) -> str:
    """[first day, days to go on, "weekdays" or another basis] -> the day. The last day counts: 3 days from the 4th end on the 6th."""
    start, n, basis, *rest = val
    try:
        return go_on(datetime.date.fromisoformat(str(start)), int(n), basis in WEEKDAYS, holidays(rest[0]) if rest else ()).isoformat()
    except (ValueError, OverflowError) as e:
        raise CalcError("range") from e


def _latest(val: Any, lang: str) -> str:
    return max(map(str, val))


def last_day(start: datetime.date, rows: Sequence[Sequence[Any]], weekdays: bool, off: Collection[str] = ()) -> datetime.date:
    """The day stages begun on `start` are done. A row is [days, days before it, the place of the stage it goes with or 0]."""
    begins: List[datetime.date] = []
    ends: List[datetime.date] = []
    open_: List[datetime.date] = []
    for days, lag, beside in rows:
        base, gap = (begins[int(beside) - 1], 0) if beside else (max(open_), 1) if open_ else (start, 0)
        begins.append(go_on(base, gap + int(lag), weekdays, off))
        ends.append(go_on(begins[-1], max(0, -int(-days // 1) - 1), weekdays, off))
        open_ = [*open_, ends[-1]] if beside else [ends[-1]]
    return max(ends)


def first_day(finish: datetime.date, rows: Sequence[Sequence[Any]], weekdays: bool, off: Collection[str] = ()) -> datetime.date:
    """The latest day to begin on that has them done by `finish`."""
    start = finish
    for _ in range(12 + len(off)):
        over = (last_day(start, rows, weekdays, off) - finish).days
        if over <= 0:
            break
        start -= datetime.timedelta(over)
    while last_day(start + datetime.timedelta(1), rows, weekdays, off) <= finish:
        start += datetime.timedelta(1)
    while weekdays and start.weekday() > 4 or start.isoformat() in off:
        start -= datetime.timedelta(1)
    return start


def _back(val: Any, lang: str) -> str:
    finish, basis, rows, *rest = val
    try:
        return first_day(datetime.date.fromisoformat(str(finish)), rows, basis in WEEKDAYS, holidays(rest[0]) if rest else ()).isoformat()
    except (ValueError, OverflowError) as e:
        raise CalcError("range") from e


EXTRA.update({"day": _day, "latest": _latest, "back": _back})


def held(state: State, cid: str) -> Any:
    c = state.get(cid)
    return c.value if c is not None and c.value not in (None, "", *NONE) else None


def shape(state: State, prefix: str, items: Sequence[Tuple[int, str]]) -> List[str]:
    """What of the state decides which claims a schedule has."""
    out = [f"lag{i}" for i, _ in items if held(state, f"{prefix}lag{i}") is not None]
    out += [f"with{i}={held(state, f'{prefix}with{i}')}" for i, _ in items if held(state, f"{prefix}with{i}")]
    return out + [k for k in ("finish", "rest") if held(state, prefix + k) is not None]


def rows(state: State, prefix: str, items: Sequence[Tuple[int, str]]) -> List[List[Any]]:
    """The stages as `last_day` takes them."""
    names = [x for _, x in items]
    out = []
    for k, (i, _) in enumerate(items):
        beside = held(state, f"{prefix}with{i}")
        at = names.index(beside) + 1 if beside in names[:k] else 0
        out.append([held(state, f"{prefix}d{i}") or 0, held(state, f"{prefix}lag{i}") or 0, at])
    return out


def build(state: State, prefix: str, items: Sequence[Tuple[int, str]], inputs: List[Dict[str, Any]], ask: Callable[..., str],
          make: Callable[..., str], bases: Sequence[str], max_days: int) -> None:
    """The inputs and results of a schedule."""
    ref = lambda cid: {"ref": cid}  # noqa: E731
    words = lambda en, ko: {"en": en, "ko": ko}  # noqa: E731
    p, date = prefix, r"(\d{4}-\d{2}-\d{2})"
    basis, start = p + "basis", p + "start"
    finish = held(state, p + "finish") is not None
    if finish:  # never read from a sentence by itself: a date there is the first day (see goa.schedule)
        inputs.append({"id": p + "finish", "type": CONSTRAINT, "label": words("finish by", "맞출 종료일"), "parse": "pattern", "pattern": "finish by: " + date, "keywords": ["맞출 종료일", "finish by"]})
    else:
        inputs.append({"id": start, "type": ASSUMPTION, "label": words("start date", "시작일"), "parse": "pattern", "pattern": date, "keywords": ["시작일", "start date"]})
    inputs.append({"id": basis, "type": ASSUMPTION, "label": words("days counted", "날짜 기준"), "parse": "choice", "options": list(bases)})
    rest = held(state, p + "rest") is not None
    if rest:  # like the last day, only goa.schedule reads it
        inputs.append({"id": p + "rest", "type": CONSTRAINT, "label": words("days off", "쉬는 날"), "parse": "pattern", "pattern": "days off: " + date, "keywords": ["쉬는 날", "days off"]})
    more, by = ([p + "rest"], [ref(p + "rest")]) if rest else ([], [])
    names = [x for _, x in items]
    plan = rows(state, p, items)
    days = {i: ask("d", i, name, max=max_days) for i, name in items}
    lags: Dict[int, str] = {}
    for i, name in items:
        if held(state, f"{p}lag{i}") is not None:
            lags[i] = f"{p}lag{i}"
            inputs.append({"id": lags[i], "type": ASSUMPTION, "label": words(f"{name} delay", f"{name} 늦춘 날"), "parse": "number", "keywords": [f"{name} 늦춘 날".lower(), f"{name} delay".lower()], "min": -MAX_LAG, "max": MAX_LAG})
    if finish:
        value = [[ref(days[i]), ref(lags[i]) if i in lags else 0, row[2]] for (i, _), row in zip(items, plan)]
        make("start", words("start date", "시작일"), [p + "finish", basis, *days.values(), *lags.values(), *more], {"back": [ref(p + "finish"), ref(basis), value, *by]})
    open_: List[str] = []
    ends: List[str] = []
    begins: List[str] = []
    parts: List[str] = []
    args: Dict[str, Any] = {}
    for (i, name), row in zip(items, plan):
        lag = [lags[i]] if i in lags else []
        if row[2]:
            before, off = [begins[row[2] - 1]], 0
        else:
            before, off = (open_, 1) if open_ else ([start], 0)
        base = ref(before[0]) if len(before) == 1 else {"latest": [ref(x) for x in before]}
        b = make(f"b{i}", words(f"{name} start", f"{name} 시작"), [*before, basis, *lag, *more], {"day": [base, {"sum": [off, ref(lag[0])]} if lag else off, ref(basis), *by]})
        e = make(f"e{i}", words(f"{name} end", f"{name} 종료"), [b, days[i], basis, *more], {"day": [ref(b), {"max": [0, {"sub": [{"ceil": ref(days[i])}, 1]}]}, ref(basis), *by]})
        begins.append(b)
        ends.append(e)
        open_ = [*open_, e] if row[2] else [e]
        parts.append(name.replace("{", "").replace("}", "") + f" {{b{i}}}~{{e{i}}}")
        args[f"b{i}"], args[f"e{i}"] = ref(b), ref(e)
    tops = ends if lags or len(open_) > 1 or any(r[2] for r in plan) else open_
    make("end", words("end date", "종료일"), tops, ref(tops[0]) if len(tops) == 1 else {"latest": [ref(x) for x in tops]})
    text = ", ".join(parts)
    if rest:
        args["rest"] = ref(p + "rest")
    make("total", words("schedule", "일정표"), [v["ref"] for v in args.values()],
         {"format": words(text + (" (days off: {rest})" if rest else " (public holidays not considered)"), text + (" (쉬는 날 {rest} 제외)" if rest else " (공휴일은 반영하지 않음)")), "args": args}, DECISION)
    _log.debug("%d stages, %d of them moved, %s", len(names), len(lags), "back from the last day" if finish else "from the first day")


__all__ = ["MAX_LAG", "WEEKDAYS", "build", "count", "first_day", "go_on", "held", "holidays", "last_day", "rows", "shape"]
