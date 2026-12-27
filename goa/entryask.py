"""Questions about the items of a list that take a small sum to answer: how far apart two are, which place one has, the value in the
middle, and what people ask of one kind of list ("영희는 얼마 받아?", "제일 많이 오른 달은?", "Did chicken win?").

A question is read with its items and numbers marked, as goa.entries reads a change, and only when nothing but the question is left of
it. One table row is one question: the kinds it is for, its wordings and what answers it. The answers store nothing."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, Callable, List, NamedTuple, Optional, Tuple

from . import entries, frames, i18n, inquiry, listask, listkinds, lists, log, notes, offers, specskill
from .frames import NAME, NUM
from .ontology import Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("entryask")


class Row(NamedTuple):
    i: int
    name: str
    value: Any
    unit: str


class _Q(NamedTuple):
    """A question about one list, and what its wording caught."""
    a: "Agent"
    m: entries.Marked
    g: Any                       # the match
    rest: str
    state: State                 # with every step of it done
    rows: List[Row]
    say: "inquiry._Words"

    @property
    def skill(self) -> Any:
        return self.m.job.skill

    def get(self, field: str) -> Any:
        c = self.state.get(f"{self.skill.name}.{field}")
        return c.value if c is not None and c.status == "confirmed" else None

    def row(self, group: str) -> Optional[Row]:
        g = self.g.groupdict()
        mark = g.get(group) or g.get(group + "2")
        return next((r for r in self.rows if mark and r.i == self.m.items[mark].i), None)

    def shown(self, v: Any, row: Optional[Row] = None) -> str:
        v = round(v, 2) if isinstance(v, float) else v
        return i18n.number(v) + (row.unit if row is not None else self.rows[0].unit if self.one_unit else "")

    @property
    def one_unit(self) -> bool:
        return len({r.unit for r in self.rows}) == 1


def _rows(job: Any, state: State, ko: bool) -> List[Row]:
    skill, out = job.skill, []
    for cid, name, value in skill.amounts(state):
        if type(value) not in (int, float):
            continue
        i = next(k for k, x in skill.items if x == name)
        y = state.get(f"{skill.name}.y{i}")
        unit = str(y.value) if y is not None and y.value else skill.unit
        if skill.kind == lists.PLAN:
            unit = "일" if ko else " days"
        elif unit and not ko and unit[0].isalpha():
            unit = " " + unit
        out.append(Row(i, name, value, unit))
    return out


# --- the answers ---------------------------------------------------------------------------------------------------------------------------
_MORE_KO = r"크|커|큰|비싸|비싼|많|높|길|긴|오래|앞서|잘"
_LESS_KO = r"작|적|싸|싼|저렴|낮|짧|못"
_MORE_EN = r"bigger|larger|greater|higher|more(?: expensive)?|longer|better|ahead of|above|over"
_LESS_EN = r"smaller|less|lower|cheaper|shorter|fewer|worse|behind|below|under"
_ADJ_KO = rf"(?:더\s)?(?P<adj>{_MORE_KO}|{_LESS_KO})[가-힣]*(?:\s?(?:걸려|걸리)[가-힣]*)?"
_ADJ_EN = rf"(?P<adj>{_MORE_EN}|{_LESS_EN})"
_TOP_EN = r"(?P<adj>biggest|largest|highest|most expensive|longest|greatest|most|smallest|lowest|cheapest|shortest|least|fewest)"
_IS = r"(?:은|는|이|가)"


def _less(q: _Q) -> bool:
    return bool(re.match(rf"(?:{_LESS_KO}|{_LESS_EN}|smallest|lowest|cheapest|shortest|least|fewest)", q.g.groupdict().get("adj") or ""))


def _apart(q: _Q) -> Optional[str]:
    x, y = q.row("a"), q.row("b")
    if x is None or y is None or x is y or x.unit != y.unit:
        return None
    big, small = (x, y) if x.value >= y.value else (y, x)
    gap = q.shown(big.value - small.value, big)
    both = f"{big.name} {q.shown(big.value, big)}, {small.name} {q.shown(small.value, small)}"
    if big.value == small.value:
        return q.say(f"차이가 없습니다. {both}입니다.", f"There is no difference: {both}.")
    return q.say(f"차이는 {gap}입니다. {i18n.josa(big.name, '이/가')} 더 큽니다({both}).", f"The difference is {gap}: {big.name} is the bigger one ({both}).")


def _bigger(q: _Q) -> Optional[str]:
    x, y = q.row("a"), q.row("b")
    if x is None or y is None or x is y or x.unit != y.unit:
        return None
    yes = x.value < y.value if _less(q) else x.value > y.value
    both = f"{x.name} {q.shown(x.value, x)}, {y.name} {q.shown(y.value, y)}"
    if x.value == y.value:
        return q.say(f"아니요, 둘이 같습니다. {both}입니다.", f"No, they are the same: {both}.")
    gap = q.shown(abs(x.value - y.value), x)
    return q.say(f"{'네' if yes else '아니요'}, {both}입니다. 차이는 {gap}입니다.", f"{'Yes' if yes else 'No'}: {both}. The difference is {gap}.")


def _place(q: _Q) -> Optional[str]:
    x = q.row("a")
    if x is None or not q.one_unit:
        return None
    less = _less(q)
    k = 1 + sum(1 for r in q.rows if (r.value < x.value if less else r.value > x.value))
    same = [r.name for r in q.rows if r.value == x.value and r is not x]
    tie = q.say(f" {i18n.josa(', '.join(same), '와/과')} 같은 값입니다.", f" It ties with {i18n.join(same, 'en')}.") if same else ""
    if q.skill.kind in (listkinds.SCORE, listkinds.VOTE):
        return q.say(f"{i18n.josa(x.name, '은/는')} {k}등입니다. {len(q.rows)}{'명' if q.skill.kind == listkinds.SCORE else '개'} 가운데 {q.shown(x.value, x)}입니다.", f"{x.name} is number {k} of {len(q.rows)} with {q.shown(x.value, x)}.") + tie
    return q.say(f"{i18n.josa(x.name, '은/는')} {q.shown(x.value, x)}으로 {len(q.rows)}개 가운데 {k}번째로 {'작습니다' if less else '큽니다'}.".replace(f"{q.shown(x.value, x)}으로", i18n.josa(q.shown(x.value, x), "으로/로")) + tie,
                 f"{x.name} is number {k} of {len(q.rows)}, {'smallest' if less else 'largest'} first, with {q.shown(x.value, x)}." + tie)


def _first(q: _Q) -> Optional[str]:
    x = q.row("a")
    if x is None or not q.one_unit:
        return None
    last = bool(re.search(r"꼴찌|꼴등|마지막|\b(?:last|lose|lost|losing|worst|lowest)\b", q.g.group("place")))
    best = (min if last else max)(r.value for r in q.rows)
    top = [r for r in q.rows if r.value == best]
    yes = x in top
    what = q.say("꼴찌" if last else "1등", "last" if last else "first")
    who = ", ".join(r.name for r in top) if q.say.ko else i18n.join([r.name for r in top], "en")
    extra = "" if yes and len(top) == 1 else q.say(f" {i18n.josa(x.name, '은/는')} {q.shown(x.value, x)}입니다.", f" {x.name} has {q.shown(x.value, x)}.") if not yes else ""
    if yes and len(top) > 1:
        return q.say(f"네, 공동 {what}입니다. {i18n.josa(who, '이/가')} {q.shown(best)}입니다.", f"Yes, tied for {what}: {who} have {q.shown(best)}.")
    return q.say(f"{'네' if yes else '아니요'}, {what}은 {q.shown(best)}인 {who}입니다.".replace(f"{what}은", i18n.josa(what, "은/는")) + extra, f"{'Yes' if yes else 'No'}, {who} {'is' if len(top) == 1 else 'are'} {what} with {q.shown(best)}." + extra)


def _lead(q: _Q) -> Optional[str]:
    if len(q.rows) < 2 or not q.one_unit:
        return None
    by = sorted(q.rows, key=lambda r: -r.value)
    x, y = by[0], by[-1 if q.g.groupdict().get("last") else 1]
    return q.say(f"{q.shown(x.value - y.value)} 차이입니다. {x.name} {q.shown(x.value)}, {y.name} {q.shown(y.value)}입니다.", f"The gap is {q.shown(x.value - y.value)}: {x.name} {q.shown(x.value)}, {y.name} {q.shown(y.value)}.")


def _nth(q: _Q) -> Optional[str]:
    k = q.g.groupdict().get("k") or ""
    n = {"": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "second": 2, "third": 3, "fourth": 4, "fifth": 5}.get(k) or int(k)
    if not q.one_unit:
        return None
    if n > len(q.rows):
        return q.say(f"항목이 {len(q.rows)}개뿐입니다.", f"There are only {len(q.rows)} items.")
    values = sorted({r.value for r in q.rows}, reverse=not _less(q))
    if n > len(values):
        return None
    top = [r for r in q.rows if r.value == values[n - 1]]
    who = ", ".join(r.name for r in top) if q.say.ko else i18n.join([r.name for r in top], "en")
    return q.say(f"{who}입니다. {q.shown(top[0].value)}입니다.", f"{who}, with {q.shown(top[0].value)}.")


def _median(q: _Q) -> Optional[str]:
    if not q.one_unit:
        return None
    by = sorted(r.value for r in q.rows)
    k = len(by)
    mid = by[k // 2] if k % 2 else (by[k // 2 - 1] + by[k // 2]) / 2
    mid = int(mid) if isinstance(mid, float) and mid.is_integer() else mid
    line = ", ".join(q.shown(v) for v in by) if k <= 12 else q.say(f"{k}개 값", f"{k} values")
    return q.say(f"중앙값은 {q.shown(mid)}입니다. 작은 것부터 {line}입니다.", f"The median is {q.shown(mid)}. From the smallest: {line}.")


def _many(q: _Q) -> str:
    names = ", ".join(r for _, r in q.skill.items)
    k = len(q.skill.items)
    return q.say(f"모두 {k}개입니다. {names}입니다.", f"There are {k} items: {names}.")


def _sorted(q: _Q) -> Optional[str]:
    if not q.one_unit:
        return None
    less = _less(q)
    by = sorted(q.rows, key=lambda r: r.value if less else -r.value)
    lines = "\n".join(f"{k}. {r.name}: {q.shown(r.value)}" for k, r in enumerate(by, 1))
    return q.say(f"{'작은' if less else '큰'} 순서로 적었습니다. 저장된 순서는 그대로입니다.\n{lines}", f"The items, {'smallest' if less else 'largest'} first. The list itself keeps its order.\n{lines}")


def _sum(q: _Q) -> Optional[str]:
    marks = list(dict.fromkeys(re.findall(NAME, q.g.group("items"))))
    said = [next((r for r in q.rows if r.i == q.m.items[c].i), None) for c in marks]
    if None in said or len({r.unit for r in said}) != 1 or not said:     # type: ignore[union-attr]
        return None
    rows = [r for r in q.rows if r not in said] if q.g.groupdict().get("out") else said
    if not rows or len({r.unit for r in rows}) != 1:      # type: ignore[union-attr]
        return None
    whole = q.shown(sum(r.value for r in rows), rows[0])      # type: ignore[union-attr]
    parts = ", ".join(f"{r.name} {q.shown(r.value, r)}" for r in rows)      # type: ignore[union-attr]
    return q.say(f"합치면 {whole}입니다({parts}).", f"That adds up to {whole} ({parts}).")


def _at_least(q: _Q) -> Optional[str]:
    n = q.m.numbers[q.g.group("n")]
    bound = entries._fits(q.skill, q.state, q.rows[0].i, n)
    if bound is None or not q.one_unit:
        return None
    op = q.g.group("op")
    test = (lambda v: v >= bound) if op in ("이상", "at least", "or more", "or above", "or higher") else (lambda v: v <= bound) if op in ("이하", "at most", "or less") else (lambda v: v < bound) if op in ("미만", "under", "below", "less than") else (lambda v: v > bound)
    rows = [r for r in q.rows if test(r.value)]
    who = ", ".join(f"{r.name} {q.shown(r.value)}" for r in rows)
    people = q.skill.kind in (listkinds.SCORE, lists.SPLIT, listkinds.PAY)
    if not rows:
        return q.say(f"{'한 명도' if people else '하나도'} 없습니다.", "None of them.")
    return q.say(f"{len(rows)}{'명' if people else '개'}입니다. {who}입니다.", f"{len(rows)} of {len(q.rows)}: {who}.")


def _share(q: _Q) -> Optional[str]:
    x, total = q.row("a"), sum(r.value for r in q.rows)
    if x is None or not total or not q.one_unit:
        return None
    part = f"{i18n.number(round(x.value / total * 100, 1))}%"
    return q.say(f"{part}입니다. {q.shown(total)} 가운데 {x.name} {q.shown(x.value)}입니다.", f"{part}: {x.name} has {q.shown(x.value)} of {q.shown(total)}.")


# split
def _each(q: _Q) -> Optional[str]:
    share = q.get("share")
    return None if share is None else q.say(f"한 사람당 {i18n.number(share)}입니다. 합계 {i18n.number(q.get('total'))}, {len(q.rows)}명입니다.", f"It is {i18n.number(share)} per person: {i18n.number(q.get('total'))} among {len(q.rows)}.")


def _owes(q: _Q) -> Optional[str]:
    x, share, moves = q.row("a"), q.get("share"), q.get("transfers")
    if x is None or share is None or moves is None:
        return None
    pays, gets = [], []
    for part in re.finditer(r"(?P<from>[^→]+?)\s→\s(?P<to>.+?)\s(?P<n>\d[\d,]*(?:\.\d+)?)(?:원)?(?:,\s|$)", str(moves)):
        (pays if part["from"] == x.name else gets if part["to"] == x.name else []).append((part["to"] if part["from"] == x.name else part["from"], part["n"]))
    why = q.say(f"낸 돈은 {i18n.number(x.value)}, 한 사람당 {i18n.number(share)}입니다.", f"{x.name} paid {i18n.number(x.value)} and each share is {i18n.number(share)}.")
    if pays:
        return q.say(f"{i18n.josa(x.name, '은/는')} " + ", ".join(f"{who}에게 {n}" for who, n in pays) + f"을 보내면 됩니다. {why}", f"{x.name} pays " + i18n.join([f"{who} {n}" for who, n in pays], "en") + f". {why}")
    if gets:
        whole = q.shown(sum(specskill._amount(n, "") for _, n in gets))
        nothing = bool(re.search(r"보내|내야|내면|줘야|주면|갚|이체|송금|\b(?:owe|pay|send|give)\b", q.m.t))
        lead = q.say(f"{i18n.josa(x.name, '은/는')} 보낼 돈이 없고 " if nothing else f"{i18n.josa(x.name, '은/는')} ", f"{x.name} owes nothing and gets " if nothing else f"{x.name} gets ")
        return lead + q.say(f"{i18n.josa(whole, '을/를')} 받습니다(" + ", ".join(f"{who} {n}" for who, n in gets) + f"). {why}", f"{whole} back (" + ", ".join(f"{n} from {who}" for who, n in gets) + f"). {why}")
    return q.say(f"{i18n.josa(x.name, '은/는')} 보낼 돈도 받을 돈도 없습니다. {why}", f"{x.name} owes nothing and gets nothing back. {why}")


# figures by period
def _step(new: Row, old: Row, q: _Q) -> str:
    gap = new.value - old.value
    part = f", {'+' if gap > 0 else ''}{i18n.number(round(gap / abs(old.value) * 100, 1))}%" if old.value else ""
    return f"{'+' if gap > 0 else ''}{q.shown(gap)}{part}"


def _growth(q: _Q) -> Optional[str]:
    g = q.g.groupdict()
    new = q.row("a")
    at = q.rows.index(new) if new in q.rows else 0
    old = q.row("b") if g.get("b") else q.rows[at - 1] if at else None
    if new is None or old is None or new is old:
        return q.say(f"{i18n.josa(new.name, '은/는')} 첫 기록이라 견줄 앞의 값이 없습니다.", f"{new.name} is the first one, so there is nothing before it to compare with.") if new is not None and new is not old else None
    word = q.say("늘었습니다" if new.value > old.value else "줄었습니다" if new.value < old.value else "그대로입니다", "up" if new.value > old.value else "down" if new.value < old.value else "unchanged")
    part = f"{i18n.number(abs(round((new.value - old.value) / abs(old.value) * 100, 1)))}%" if old.value else ""
    gap = q.shown(abs(new.value - old.value))
    was = f"{q.shown(old.value)} → {q.shown(new.value)}"
    return q.say(f"{i18n.josa(new.name, '은/는')} {old.name}보다 {part + ', ' if part else ''}{gap} {word}({was}).", f"{new.name} is {word} {part + ', ' if part else ''}{gap} on {old.name} ({was}).")


def _grew_most(q: _Q) -> Optional[str]:
    if len(q.rows) < 2:
        return None
    down = bool(re.search(r"떨어|줄|내린|감소|하락|\b(?:fell|dropped|declined|decreased|shrank)\b", q.g.group("how") or ""))
    steps = list(zip(q.rows[1:], q.rows))
    new, old = (min if down else max)(steps, key=lambda p: p[0].value - p[1].value)
    if (new.value >= old.value) if down else (new.value <= old.value):
        return q.say(f"앞보다 {'줄어든' if down else '늘어난'} 기록이 없습니다.", f"None of them {'fell' if down else 'grew'}.")
    return q.say(f"{new.name}입니다. {old.name}보다 {_step(new, old, q)}입니다.", f"{new.name}: {_step(new, old, q)} on {old.name}.")


# plan
def _later(q: _Q) -> Optional[str]:
    n = q.m.numbers[q.g.group("n")] if q.g.groupdict().get("n") else None
    q.skill._seen(q.state)
    week = 7
    days = week if n is None else n.value * week if n.unit in ("주", "주일") or n.unit.startswith("week") else n.value if n.unit in ("일", "일간", "day", "days") else None
    start = q.get("start")
    if days is None or start is None or type(days) is not int or not 0 < days < 3700:
        return None
    way = -1 if re.search(r"일찍|앞당|당기|빨리|\b(?:early|earlier|sooner)\b", q.g.group()) else 1
    to = (datetime.date.fromisoformat(str(start)) + datetime.timedelta(days * way)).isoformat()
    trial = q.state.copy()
    old = trial.get(f"{q.skill.name}.start")
    trial.correct_all([Claim(old.id, old.type, to, label=old.label)])
    end = inquiry._finish(q.skill, trial).get(f"{q.skill.name}.end")
    if end is None or end.value is None:
        return None
    return q.say(f"{end.value}에 끝납니다. 시작을 {start}에서 {to}로 옮긴 계산이고, 지금 일정은 {q.get('end')}에 끝납니다. 저장된 값은 그대로입니다.", f"It would end on {end.value}. That is with the start moved from {start} to {to}; it ends on {q.get('end')} now. Nothing stored was changed.")


def _stage_day(q: _Q) -> Optional[str]:
    x = q.row("a")
    first = bool(re.search(r"시작|착수|\b(?:start|begin)", q.g.group("what")))
    day = q.get(f"{'b' if first else 'e'}{x.i}") if x else None
    return None if x is None or day is None else q.say(f"{i18n.josa(x.name, '은/는')} {day}에 {'시작합니다' if first else '끝납니다'}. 기간은 {q.shown(x.value, x)}입니다.", f"{x.name} {'starts' if first else 'finishes'} on {day}. It takes {q.shown(x.value, x)}.")


# ledger, subscriptions, what was spent, a recipe
def _part_of(q: _Q) -> Optional[str]:
    x, y = q.row("a"), q.row("b")
    if x is None or y is None or x is y or x.unit != y.unit or not y.value:
        return None
    return q.say(f"{i18n.number(round(x.value / y.value * 100, 1))}%입니다. {x.name} {q.shown(x.value, x)}, {y.name} {q.shown(y.value, y)}입니다.", f"{i18n.number(round(x.value / y.value * 100, 1))}%: {x.name} {q.shown(x.value, x)} of {y.name} {q.shown(y.value, y)}.")


def _room(q: _Q) -> Optional[str]:
    """"매달 100만원 남기려면 식비 얼마까지": what is left moves one for one with an amount that is spent."""
    x, left = q.row("a"), q.get("left")
    n = q.m.numbers[q.g.group("n")]
    if x is None or left is None or listkinds.income(x.name) or n.unit not in ("", "원", "won", "krw"):
        return None
    most = x.value + left - n.value
    if most < 0:
        return q.say(f"{i18n.josa(x.name, '을/를')} 0으로 줄여도 {i18n.number(left + x.value)}만 남아 {i18n.number(n.value)}에 못 미칩니다. 저장된 값은 그대로입니다.", f"Even with no {x.name} at all {i18n.number(left + x.value)} is left, short of {i18n.number(n.value)}. Nothing stored was changed.")
    cid = q.skill._amount_id(q.state, x.i)
    offers.put(q.skill.name, q.m.job.ref, [(cid, most)])
    return q.say(f"{i18n.josa(x.name, '은/는')} {i18n.number(most)}까지 쓸 수 있습니다. 그러면 {i18n.josa(i18n.number(n.value), '이/가')} 남습니다. 지금은 {x.name} {i18n.number(x.value)}에 {i18n.number(left)}이 남습니다. 저장된 값은 그대로입니다.",
                 f"You can spend up to {i18n.number(most)} on {x.name} and keep {i18n.number(n.value)}. Now {x.name} is {i18n.number(x.value)} and {i18n.number(left)} is left. Nothing stored was changed.")


def _in_a_year(q: _Q) -> Optional[str]:
    left = q.get("left")
    return None if left is None else q.say(f"1년이면 {i18n.josa(i18n.number(left * 12), '이/가')} 모입니다. 한 달에 {i18n.number(left)}씩 12개월입니다.", f"In a year it comes to {i18n.number(left * 12)}: {i18n.number(left)} a month for 12 months.")


def _saved(q: _Q) -> Optional[str]:
    x = q.row("a")
    year = bool(re.search(r"1 ?년|일 ?년|연간|해마다|매년|\b(?:year|annual)", q.m.t)) or any(n.unit == "년" for n in q.m.numbers.values())
    if x is None:
        return None
    k, total = (12 if year else 1), sum(r.value for r in q.rows)
    return q.say(f"{'1년에' if year else '한 달에'} {i18n.josa(i18n.number(x.value * k), '을/를')} 아낍니다. {x.name} 없이 {'1년' if year else '한 달'} {i18n.number((total - x.value) * k)}입니다. 저장된 값은 그대로입니다.", f"You save {i18n.number(x.value * k)} a {'year' if year else 'month'}. Without {x.name} it is {i18n.number((total - x.value) * k)} a {'year' if year else 'month'}. Nothing stored was changed.")


def _left_of(q: _Q) -> Optional[str]:
    n, total = q.m.numbers[q.g.group("n")], q.get("total")
    if total is None or n.unit not in ("", "원", "won", "krw"):
        return None
    rest = n.value - total
    return q.say(f"{i18n.josa(i18n.number(rest), '이/가')} 남습니다. {i18n.number(n.value)} 가운데 {i18n.josa(i18n.number(total), '을/를')} 썼습니다." if rest >= 0 else f"남지 않고 {i18n.josa(i18n.number(-rest), '이/가')} 모자랍니다. {i18n.number(total)} 썼습니다.",
                 f"{i18n.number(rest)} is left of {i18n.number(n.value)} after {i18n.number(total)}." if rest >= 0 else f"Nothing is left: {i18n.number(total)} is {i18n.number(-rest)} over {i18n.number(n.value)}.")


def _for_so_many(q: _Q) -> Optional[str]:
    x, n = q.row("a"), q.m.numbers[q.g.group("n")]
    basis, a = q.get("base") or q.get("serves"), q.state.get(f"{q.skill.name}.a{q.m.items[q.g.group('a')].i}")
    if x is None or a is None or type(basis) not in (int, float) or not basis or not n.value:
        return None
    need = listask._rounded(a.value * n.value / basis, 0.5)
    return q.say(f"{n.said}이면 {i18n.josa(x.name, '은/는')} {q.shown(need, x)} 필요합니다. 저장된 값은 그대로입니다.", f"For {i18n.number(n.value)} you need {q.shown(need, x)} of {x.name}. Nothing stored was changed.")


# --- the table --------------------------------------------------------------------------------------------------------------------------------
_K = entries._LEADS_IF.replace("만약에?|만일|", "")
_O = r"^\W*(?:(?:and|so|then|ok(?:ay)?|but|hmm|now|well)[\s,]+)*"
_WITH = r"\s?(?:이랑|랑|와|과|하고|이?와|, ?)\s?"
_UNITS_WORD = r"(?:몇 ?(?:점|표|개|원|일|분|시간|칼로리|명)|얼마나?|어느 ?정도)"
_ITEM_WORD = r"(?:항목|품목|것|거|게|사람|달|단계|메뉴|지출|안건|과목|구독|월|주|날)"
_PLACE_KO = r"(?P<place>1 ?등|일 ?등|1 ?위|일 ?위|우승|선두|꼴찌|꼴등|이겼|이긴|이기고|이겨|당선|(?:제일|가장) (?:높|커|크|많))[가-힣]*"
_ONE = r"(?:the )?"

_TABLE: Tuple[Tuple[Tuple[str, ...], str, Callable[[_Q], Optional[str]]], ...] = (
    # what people ask of one kind of list
    ((lists.SPLIT,), rf"(?:^|\s)(?:(?:한 ?사람|한 ?명|각자|1 ?인|인|일인|사람|각각)(?:당|에|이|은)?\s?(?:얼마(?:씩)?|씩 얼마)|\b(?:how much|what)\b.*\b(?:per (?:person|head)|each|apiece)\b)", _each),
    ((lists.SPLIT,), rf"{_K}(?P<a>{NAME}){_IS}?\s(?:(?:누구|누가|누굴)(?:한테|에게|에게서|한테서|에게)?\s)?(?:얼마(?:나|를)?\s?)?(?:돌려\s?)?(?:보내|내야|내면|줘야|주면|더 ?내|갚|이체|송금|받)[가-힣]*(?:\s(?:하|해|돼|되)[가-힣]*)?", _owes),
    ((lists.SPLIT,), rf"{_O}(?:how much|what|who|whom) (?:does|do|will|should|must) (?P<a>{NAME}) (?:have to |need to |still )?(?:owe|pay|send|give|get back|get|receive)(?: back)?(?: to whom)?", _owes),
    ((listkinds.SERIES,), rf"{_K}(?P<a>{NAME})(?:은|는|이|가|의|에|에는)?\s?(?:(?:전월|전달|지난 ?달|직전|앞 ?달|전 ?분기|전년|전주|바로 앞)\s?(?:대비|보다|에 ?비해|과 비교해)?\s?)(?:얼마나|몇 ?(?:퍼센트|%|프로))?\s?(?:늘|줄|올|내|성장|증가|감소|차이|변|증감)?[가-힣]*", _growth),
    ((listkinds.SERIES,), rf"{_K}(?P<a>{NAME})(?:의|은|는)?\s?(?:성장률|증가율|증감률|상승률|감소율|증가분|증감)", _growth),
    ((listkinds.SERIES,), rf"{_O}(?:what (?:is|was) the |how much )?(?:growth|increase|change|did it (?:grow|change|rise))(?: \w+)? from (?P<b>{NAME}) to (?P<a>{NAME})", _growth),
    ((listkinds.SERIES,), rf"{_O}(?:what (?:is|was) )?(?:the )?(?:growth|increase|change|growth rate) (?:in|for|of) (?P<a>{NAME})", _growth),
    ((listkinds.SERIES,), rf"{_K}(?:제일|가장)\s(?:많이\s|크게\s)?(?P<how>오른|올랐던|늘어난|늘은|성장한|증가한|뛴|떨어진|줄어든|내린|감소한|하락한)\s?{_ITEM_WORD}", _grew_most),
    ((listkinds.SERIES,), rf"{_O}(?:which|what) (?:\w+ )?(?:had the (?:biggest|largest) (?P<how2>growth|increase)|(?P<how>grew|rose|increased|went up|fell|dropped|declined|decreased|shrank) (?:by )?the most)", _grew_most),
    ((lists.PLAN,), rf"{_K}(?:(?:시작(?:을|이)?|일정(?:을|이)?|착수(?:를)?)\s)?(?:(?P<n>{NUM})|한 ?주|일주일)(?:을|만)?\s?(?:정도\s)?(?:늦게|뒤에|후에|미뤄서|늦춰서?|일찍|빨리|앞당겨서?)\s?(?:시작|착수|출발)(?:하면|한다면|이면|면)", _later),
    ((lists.PLAN,), rf"{_O}(?:when (?:does|would|will) (?:it|everything|the (?:plan|schedule|project)) (?:end|finish|be done) )?if (?:we|i|it|they) (?:start|begin|starts|begins)(?:ed)? (?:(?P<n>{NUM})|a week|one week) (?:later?|early|earlier|sooner)", _later),
    ((lists.PLAN,), rf"{_K}(?P<a>{NAME})(?:은|는|이|가)?\s?(?:언제\s)?(?P<what>끝나|끝|종료|완료|마감|마치|시작|착수)[가-힣]*(?:\s?(?:날|날짜|일자|때|일))?", _stage_day),
    ((lists.PLAN,), rf"{_O}(?:when (?:does|will|do) (?:the )?(?P<a>{NAME}) (?P<what>finish|end|start|begin))(?: by)?", _stage_day),
    ((listkinds.LEDGER,), rf"{_K}(?:(?:매달|매월|한 ?달에?|월|다달이)\s?)?(?P<n>{NUM})(?:을|를|은|는|씩|이|만)?\s?(?:은\s)?(?:남기|저축하|모으|저금하|아끼|남게 하)려면\s(?P<a>{NAME})(?:은|는|을|를|에|로)?\s?(?:최대\s)?얼마(?:까지|나|를)?\s?(?:까지\s?)?(?:써야|쓸|쓰면|써도|줄여야|해야)?[가-힣]*", _room),
    ((listkinds.LEDGER,), rf"{_O}how much can (?:i|we) spend on (?P<a>{NAME}) (?:to|and still|if i want to|if we want to|and) (?:save|keep|have|put away) (?P<n>{NUM})(?: left)?(?: (?:a|per|each|every) month)?", _room),
    ((listkinds.LEDGER,), rf"{_K}(?:(?:이대로|이렇게)\s)?(?:1 ?|일 ?|한 ?)?(?:{NUM})?(?:년|해)?(?:이면|에|간|동안|뒤에?|후에?|에는)?\s?(?:은\s)?얼마(?:나|가|를)?\s?(?:모여|모이|모을|모아|저축|쌓)[가-힣]*", _in_a_year),
    ((listkinds.LEDGER,), rf"{_O}how much (?:would|will|can|do|could) (?:i|we) (?:save|keep|have left|put away|have saved) (?:in|over|after|per|every|each) (?:a |one )?year", _in_a_year),
    ((listkinds.SUBS,), rf"{_K}(?P<a>{NAME})(?:을|를|만)?\s?(?:해지하|끊으|빼|취소하|없애|안 ?보|안 ?쓰)[가-힣]{{0,2}}면\s(?:(?:1 ?년에?|일 ?년에?|{NUM}에?|한 ?달에?|매달|매년|연간|월)\s?)?얼마(?:나|를)?\s?(?:아껴|아끼|아낄|절약|절감|줄어|이득|덜)[가-힣]*", _saved),
    ((listkinds.SUBS,), rf"{_O}how much (?:do|would|will|can|could) (?:i|we) save (?:(?:a|per|each|every|in a) (?:year|month) )?(?:if (?:i|we) (?:cancel|drop|quit|stop|remove)(?:led)?|by (?:cancel(?:l)?ing|dropping|quitting)|without) (?P<a>{NAME})(?: (?:a|per|each|every|in a) (?:year|month))?", _saved),
    ((lists.SPENT, lists.TABLE, lists.QUOTE, listkinds.COST), rf"{_K}(?:총\s|전체\s|예산\s)?(?P<n>{NUM})\s?(?:중에?서?|에서|가운데|있으면|가지고)\s?(?:이제\s)?얼마(?:나|가)?\s?남[가-힣]*", _left_of),
    ((listkinds.VOTE, listkinds.SCORE), rf"{_K}(?P<a>{NAME})(?:의|은|는)?\s?득표율|{_O}(?:what(?:['’]s| is) )?(?P<a2>{NAME})(?:['’]s)? (?:vote share|share of the votes?)", _share),
    ((listkinds.RECIPE,), rf"{_O}how (?:much|many) (?P<a>{NAME}) (?:do|would|will|should) (?:i|we) (?:need|use) (?:for|to (?:serve|feed)) (?P<n>{NUM})(?: (?:people|servings|guests|persons))?", _for_so_many),
    # what can be asked of any items
    ((), rf"{_K}(?P<a>{NAME})(?:은|는|이|가)?\s(?P<b>{NAME})의\s몇\s?(?:퍼센트|%|프로)", _part_of),
    ((), rf"{_O}(?:what (?:percent(?:age)?|share|part|portion)|how much) of (?:my |the |our )?(?P<b>{NAME}) (?:goes to|is spent on|goes on|is|goes toward|goes into) (?:the )?(?P<a>{NAME})", _part_of),
    ((), rf"{_O}(?P<a>{NAME}) (?:is|as) what (?:percent(?:age)?|share) of (?:my |the )?(?P<b>{NAME})", _part_of),
    ((), rf"{_K}(?P<a>{NAME}){_WITH}(?P<b>{NAME})(?:의|은|는)?\s?(?:값\s|금액\s)?차이", _apart),
    ((), rf"{_K}(?P<a>{NAME}){_IS}\s?(?P<b>{NAME})보다\s{_UNITS_WORD}\s{_ADJ_KO}", _apart),
    ((), rf"{_O}(?:what(?:['’]s| is) )?(?:the )?(?:difference|gap|distance) between (?:the )?(?P<a>{NAME}) and (?:the )?(?P<b>{NAME})", _apart),
    ((), rf"{_O}how far apart (?:are|is|were) (?:the )?(?P<a>{NAME}) and (?:the )?(?P<b>{NAME})", _apart),
    ((), rf"{_O}(?:by )?how much {_ADJ_EN} (?:is|are|was|were|does|did) (?:the )?(?P<a>{NAME})(?: cost| take)? than (?:the )?(?P<b>{NAME})", _apart),
    ((), rf"{_K}(?P<a>{NAME}){_IS}\s?(?P<b>{NAME})보다\s{_ADJ_KO}", _bigger),
    ((), rf"{_O}(?:is|are|does|did|was|were) (?:the )?(?P<a>{NAME}) (?:cost |take |weigh |get |have )?{_ADJ_EN}(?: (?:votes|points))?(?: than)? (?:the )?(?P<b>{NAME})", _bigger),
    ((), rf"{_K}(?P<a>{NAME}){_IS}?\s?(?:몇\s?(?:등|위)|몇\s?번째(?:로\s{_ADJ_KO})?)", _place),
    ((), rf"{_O}(?:what|which) (?:place|rank|position) (?:is|does|did) (?:the )?(?P<a>{NAME})(?: (?:in|have|get|rank))?|{_O}where does (?:the )?(?P<a2>{NAME}) rank", _place),
    ((), rf"{_K}(?P<a>{NAME}){_IS}?\s?{_PLACE_KO}", _first),
    ((), rf"{_O}(?:is|did|was|does|has|are) (?:the )?(?P<a>{NAME}) (?:in |the |come |finish |come in |get |have )*(?P<place>win(?:ning|ner|s)?|won|first|top|leading|last|lose|lost|losing)(?: place)?", _first),
    ((), rf"{_K}(?:1 ?|일 ?)(?:등|위){_WITH}(?:2 ?(?:등|위)|이 ?등|(?P<last>꼴찌|꼴등|마지막))(?:의|은|는)?\s?{_UNITS_WORD}?\s?차이", _lead),
    ((), rf"{_O}(?:what(?:['’]s| is) )?(?:the )?(?:gap|difference|margin|distance) between (?:the )?(?:first|top|highest|best|winner)(?: place| one)? and (?:the )?(?:second|runner[- ]up|(?P<last>last|lowest|bottom|worst))(?: place| one)?", _lead),
    ((), rf"{_O}how (?:many|much|far)(?: \w+)? (?:ahead is|did) (?:the )?(?:winner|first place|leader)(?: win by)?", _lead),
    ((lists.PLAN,), rf"{_K}(?:(?P<k>두|세|네|다섯|\d{{1,2}})\s?번째로|제일|가장)\s{_ADJ_KO}\s?{_ITEM_WORD}", _nth),
    ((lists.PLAN,), rf"{_O}(?:which|what)(?: \w+)? (?:is|takes) (?:the )?(?:(?P<k>second|third|fourth|fifth)[- ])?{_TOP_EN}(?: (?:item|stage|one|task|time))?", _nth),
    ((), rf"{_K}(?:중앙값|중간값|메디안)|{_O}(?:what(?:['’]s| is) )?(?:the )?median(?: (?:value|amount|price|score))?", _median),
    ((), rf"{_K}(?:항목|품목|목록)(?:이|은|는|에)?\s?(?:모두|전부|총|다 ?해서)?\s?(?:몇\s?(?:개|가지|건|항목))|{_O}how many (?:items|entries|things|lines)(?: are)?(?: there| in (?:it|the list|total|all))*", _many),
    ((), rf"{_O}(?:show|list|sort|order|rank|arrange|put|give)(?: me)? (?:them|it|the items|everything|all|these|those|the list)(?: all)?(?: sorted| ordered| in order)? (?:from )?(?:the )?{_TOP_EN} (?:to|first)(?: (?:the )?(?:biggest|largest|highest|most expensive|longest|greatest|most|smallest|lowest|cheapest|shortest|least|fewest))?", _sorted),
    ((), rf"{_K}(?P<items>{NAME}(?:{_WITH}{NAME})*)(?:은|는|을|를)?\s?(?P<out>빼고|제외하고|제외한|뺀|말고)\s?(?:나머지(?:는|를|의)?\s?)?(?:다\s|전부\s|모두\s)?(?:합|합계|총합|총액|합치면|더하면|합은)[가-힣]*", _sum),
    ((), rf"{_O}(?:what(?:['’]s| is) )?(?:the )?(?:total|sum|rest) (?P<out>without|excluding|except(?: for)?|minus|not counting|leaving out) (?:the )?(?P<items>{NAME}(?:(?:, | and |, and ){NAME})*)", _sum),
    ((), rf"{_O}(?:what|how much) (?:do|does|would|will|are|is) (?:the )?(?P<items>{NAME}(?:(?:, | and |, and | plus ){NAME})+) (?:add up to|come to|make|cost|sum to|total|amount to)?(?: together| in total| combined| altogether)?", _sum),
    ((), rf"{_K}(?P<n>{NUM})\s?(?P<op>이상|이하|미만|초과|넘는|넘은)(?:인|은|는|을|이)?\s?(?:맞은\s|받은\s)?(?:{_ITEM_WORD}(?:은|는|이|가)?\s)?몇\s?(?:명|개|건|가지|표|곳)", _at_least),
    ((), rf"{_O}how many(?: (?:items|people|of them|students|stages))? (?:scored|got|are|have|had|cost|take|were|reached) (?P<op>at least|at most|over|under|above|below|more than|less than) (?P<n>{NUM})(?: or more)?", _at_least),
)
_PATTERNS = [(kinds, lazy(pattern), does) for kinds, pattern, does in _TABLE]
# words a list has in common with its question
_TALK = lazy(r"언제\s?(?:쯤\s?)?끝[가-힣]*|종료일[가-힣]*|(?:항목|금액|점수|표|순서|결과|한 ?달에?|매달|월)(?=\s|$|[은는이가])|\b(?:a|per|each|every|in) (?:month|year)\b|\bplace\b|\bright now\b|\bin total\b|\bvotes?\b|\bpoints?\b|\bwhen does it (?:end|finish)\b|\bback\b|\btogether\b|\bitems?\b")


def read(a: "Agent", text: str) -> Optional[Tuple[Any, str]]:
    """(the list, its answer) for a question of the table; None for any other message."""
    s = str(text)
    if not a.n or len(s) > entries.MAX_CHARS or "\n" in s.strip():
        return None
    jobs = a._jobs()
    listed = sorted((j for j in jobs if isinstance(j.skill, lists.ListSkill) and j.skill.kind in entries.KINDS), key=lambda j: -int(j.skill.name[4:]))
    if not listed:
        return None
    low = " ".join(s.lower().split())
    others = any(isinstance(j.skill, specskill.SpecSkill) and not isinstance(j.skill, lists.ListSkill) for j in jobs)
    called = [j for j in listed if j.skill.owns(low)]
    for job in called or listed:
        m = entries.mark(s, [job])
        if m is None or others and not m.items and not called or entries._others(a, low, m, [j for j in jobs if not isinstance(j.skill, lists.ListSkill)] + [job]):
            continue
        t = re.sub(frames.JOB + r"(?:에서|에|의|은|는)?\s?", "", m.t)
        for kinds, pattern, does in _PATTERNS:
            if kinds and job.skill.kind not in kinds:
                continue
            hit = pattern.search(t)
            if hit is None or not entries._only_asks(m, _TALK.sub(" ", t[:hit.start()] + " " + t[hit.end():])):
                continue
            state = inquiry.done(job)
            say = inquiry._Words(a.lang)
            rows = _rows(job, state, say.ko)
            if not rows:
                break
            said = does(_Q(a, m, hit, t[hit.end():], state, rows, say))
            if said:
                more = say.unfinished(job)
                return job, said + (" " + more if more else "")
    return None


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    offers.clear()
    got = read(a, text)
    if got is None:
        return None
    a.n += 1
    _log.info("req.%d asks about the items of %s", a.n, got[0].skill.name)
    return notes.tell(a, text, a.n, "list", got[1], got[0].ref)


__all__ = ["answer", "read"]
