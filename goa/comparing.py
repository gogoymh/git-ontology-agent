"""What a table of options (goa.compare) is asked and told: "더 싼 건?", "비용 차이는?", "C안은 비용 150만원 기간 5주",
"만약 맥북이 150만원이면 뭐가 싸?", "A안 비용을 180만원으로 바꿔줘"."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from . import compare, i18n, inquiry, listask, lists, log, notes, settled
from .ontology import ASSUMPTION, CONSTRAINT, Claim
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("comparing")

_GAP = lazy(r"차이|얼마나? ?(?:더|덜)|몇\s?\S{0,3} ?(?:더|덜)|\bdifference\b|\bhow much (?:more|less|cheaper)\b|\bgap\b")
_BETTER = lazy(r"(?:뭐|어느|어디|누|무엇)\S*\s*(?:더\s*)?(?:나아|나을|낫|좋|괜찮|추천)|비교(?:해|하면)|\bwhich (?:one )?(?:is|would be) better\b|\bcompare\b")
_TABLE = lazy(r"표로|표를|비교표|한눈에|\btable\b")
_THE = lazy(r"건|것|거|게|쪽|뭐|어느|어디|누가|[?？]|\b(?:which|what|who|one)\b")
_CHANGES = lazy(r"바꿔|변경|수정|고쳐|정정|으로 ?해|로 ?해|이래|래$|(?:이|였)었?어|\b(?:change|set|make|update|correct|actually)\b")


def answer(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    if len(t) > 200:
        return None
    for job in jobs:
        for read in (_set, _add, _asked):
            got = read(a, t, text, n, _Sheet(job), inquiry._Words(a.lang))
            if got is not None:
                _log.info("req.%d: %s of %s", n, read.__name__.strip("_"), job.skill.name)
                return got
    return None


class _Sheet:
    """The table one list holds."""

    def __init__(self, job: "inquiry.Job"):
        self.job, skill, state = job, job.skill, job.state
        self.options: List[Tuple[int, str]] = list(skill.items)
        self.criteria: List[Tuple[int, str]] = list(skill.criteria)
        c = state.get(skill.name + ".units")
        self.units = dict(zip((j for j, _ in self.criteria), str(c.value if c is not None else "").split(", ")))
        self.cells: Dict[Tuple[int, int], Any] = {(i, j): state.get(f"{skill.name}.v{i}x{j}").value for i, _ in self.options for j, _ in self.criteria if state.get(f"{skill.name}.v{i}x{j}") is not None}

    def kind(self, j: int) -> str:
        return compare.kind_of(dict(self.criteria)[j], self.units.get(j, ""))

    def said(self, t: str) -> List[Tuple[int, str]]:
        """The options `t` names."""
        out = [(m.start(), i, x) for i, x in self.options for m in [re.search((r"(?<![a-z\d])" if x[0].isascii() else r"(?<![가-힣])") + re.escape(x.lower()) + (r"(?![a-z\d])" if x[-1].isascii() else ""), t)] if m]
        return [(i, x) for _, i, x in sorted(out)]

    def named(self, t: str) -> Optional[int]:
        """The attribute `t` calls by name: its own, or another word for the same thing."""
        for j, of in sorted(self.criteria, key=lambda x: -len(x[1])):
            if of.lower() in t:
                return j
        return next((j for j, _ in self.criteria for k in [self.kind(j)] if k and re.search(rf"(?<![가-힣a-z])(?:{compare.ATTRIBUTES[k].words})(?![a-z])", t)), None)

    def by(self, t: str) -> Optional[Tuple[int, bool]]:
        """(attribute, whether the least of it is asked for) of the adjective in `t`."""
        named = self.named(t)
        order = [j for j, _ in self.criteria]
        for j in ([named] if named is not None else []) + [j for j in order if j != named]:
            a = compare.ATTRIBUTES.get(self.kind(j))
            if a is None:
                continue
            for pat, less in ((a.high, False), (a.low, True)):
                if re.search(rf"(?<![가-힣a-z])(?:{pat})", t):
                    return j, less
        if named is not None:
            m = re.search(r"(?<![가-힣])(?P<low>적|작|낮|짧|싼)|(?<![가-힣])(?P<high>많|크|큰|높|긴|길|좋)|\b(?P<low2>less|least|fewer|lower|lowest|smaller)\b|\b(?P<high2>more|most|higher|highest|bigger|larger)\b", t)
            if m:
                return named, bool(m.group("low") or m.group("low2"))
        return None

    def shown(self, j: int, v: Any) -> str:
        unit = self.units.get(j, "")
        return f"${i18n.number(v)}" if unit == "$" else i18n.number(v) + (" " if unit.isascii() and len(unit) > 2 else "") + unit

    def column(self, j: int) -> List[Tuple[str, Any]]:
        return [(x, self.cells[i, j]) for i, x in self.options if (i, j) in self.cells]


def _value(q: _Sheet, t: str) -> Optional[Tuple[int, int, Any]]:
    """(option, attribute, value) of the one value `t` gives a cell."""
    said = q.said(t)
    if len(said) != 1:
        return None
    left = t.replace(said[0][1].lower(), " ", 1)
    found = [m for m in compare._CELL.finditer(left)]
    if len(found) != 1:
        return None
    m = found[0]
    unit = (m.group("unit") or m.group("cash") or "").lower().replace("₩", "원")
    j = q.named(left[:m.start()])
    if j is None:
        fits = [k for k, _ in q.criteria if unit and compare.kind_of("", unit) == q.kind(k)]
        j = fits[0] if len(fits) == 1 else None
    if j is None:
        return None
    x = compare.into(compare.arith.amount(m.group("n")), unit, q.units.get(j, ""))
    return (said[0][0], j, int(x) if float(x).is_integer() else x) if x is not None else None


def _by(q: _Sheet, t: str) -> Optional[Tuple[int, int, Any]]:
    """"강남 월세 10% 내려줘", "raise the cost of Plan A by 50": a cell changed against what it is."""
    down = bool(re.search(r"내려|내리|줄여|줄이|낮춰|깎|\b(?:lower|cut|reduce|decrease|drop)\b", t))
    said, j = q.said(t), q.named(t)
    m = re.search(r"(\d{1,4}(?:\.\d{1,3})?)\s?(?:%|퍼센트|프로|percent)", t)
    if m:
        if len(said) != 1 or j is None or (said[0][0], j) not in q.cells:
            return None
        x = q.cells[said[0][0], j] * (100 + float(m.group(1)) * (-1 if down else 1)) / 100
        return said[0][0], j, int(round(x)) if float(round(x, 6)).is_integer() or x > 1000 else round(x, 4)
    got = _value(q, t)
    if got is None or got[:2] not in q.cells or re.search(r"(?:으로|로|까지)\s*(?:올려|내려|늘려|줄여|깎)|\bto\b", t):
        return got
    x = round(q.cells[got[:2]] + got[2] * (-1 if down else 1), 6)
    return (*got[:2], int(x) if float(x).is_integer() else x) if x >= 0 else None


def _set(a: "Agent", t: str, text: str, n: int, q: _Sheet, say: Any) -> Optional[List["Answer"]]:
    if inquiry.supposes(t) or re.search(r"[?？]", t) or not (settled.CHANGE.search(t) or _CHANGES.search(t)) or re.search(r"[두세네]\s?배|절반", t):
        return None
    got = _by(q, t) if re.search(r"%|올려|내려|늘려|줄여|깎|더해|\bby\b", t) else _value(q, t)
    if got is None:
        return None
    i, j, x = got
    label = f"{dict(q.options)[i]} {dict(q.criteria)[j]}"
    return listask._correct(a, text, n, q.job, [Claim(f"{q.job.skill.name}.v{i}x{j}", ASSUMPTION, x, label=label)])


def _add(a: "Agent", t: str, text: str, n: int, q: _Sheet, say: Any) -> Optional[List["Answer"]]:
    """"C안은 비용 150만원 기간 5주": one more option."""
    from . import listing
    if re.search(r"[?？]", t) or inquiry.supposes(t) or settled.CHANGE.search(t) and not listing._ADD.search(t):
        return None
    option, got = compare.cells(re.sub(r"\s*(?:도|을|를)?\s*(?:추가|넣어|더해)(?:해)?\s?(?:줘|주세요)?\W*$|^\W*(?:add|include)\s+", "", text.strip(), flags=re.IGNORECASE).replace(",", " ") if not re.search(r"\d,\d", text) else text)
    option = re.sub(r"^(?:그리고|참|또|also|and)\s+", "", option)
    if not option or not got or len(option) > 24 or option.lower() in {x.lower() for _, x in q.options} or len(q.options) >= lists.MAX_ITEMS:
        return None
    i, skill, claims, missed = listing.next_item(q.job), q.job.skill, [], []
    i = max([i, *(int(m.group(1)) + 1 for c in q.job.state for m in [re.match(re.escape(skill.name) + r"\.v(\d+)x", c.id)] if m)])
    for attr, x, unit in got:
        j = q.named(attr.lower()) if attr else None
        if j is None and unit:
            j = next((k for k, _ in q.criteria if compare.kind_of("", unit) == q.kind(k)), None)
        v = compare.into(x, unit, q.units.get(j, "")) if j is not None else None
        if j is None or v is None:
            missed.append(f"{attr} {i18n.number(x)}{unit}".strip())
            continue
        claims.append(Claim(f"{skill.name}.v{i}x{j}", ASSUMPTION, v, label=f"{option} {dict(q.criteria)[j]}"))
    if not claims:
        return None
    if missed:
        a._notices.append(say(f"{', '.join(missed)}: 표에 없는 항목이라 넣지 않았습니다.", f"{', '.join(missed)}: the table has no such column, so I left it out."))
    return listing._commit(a, text, n, q.job, [*q.options, (i, option)], claims)


def _asked(a: "Agent", t: str, text: str, n: int, q: _Sheet, say: Any) -> Optional[List["Answer"]]:
    if settled.CHANGE.search(t) and not inquiry.supposes(t) or inquiry._WHY.search(t) or re.search(r"어디서 ?(?:나온|온|가져)|출처|근거", t):
        return None
    tell = lambda said: notes.tell(a, text, n, "list", said, q.job.ref)  # noqa: E731
    lead = ""
    if inquiry.supposes(t):
        cut = re.search(r"(?:이라면|라면|이면|면|\bcosts?\b.*?,|,)\s*", t)
        at = max((m.end() for m in re.finditer(r"라면|이면|면(?=\s|,)|,\s", t)), default=0) if cut else 0
        m = compare._CELL.search(t)
        at = max(at, m.end() if m else 0)
        got = _value(q, t[:at])
        if got is None:
            return None
        i, j, x = got
        q.cells[i, j] = x
        lead = say(f"{dict(q.options)[i]} {i18n.josa(dict(q.criteria)[j], '이/가')} {q.shown(j, x)}라면 ", f"With {dict(q.options)[i]} at {q.shown(j, x)}, ")
        t = t[at:]
    if _TABLE.search(t):
        return tell(grid(q, say))
    by = q.by(t)
    pick = [x for _, x in q.said(t)] if len(q.said(t)) > 1 else [x for _, x in q.options]
    if _GAP.search(t):
        j = by[0] if by else q.named(t)
        rows = [r for r in q.column(j) if r[0] in pick] if j is not None else []
        if len(rows) < 2 or j is None:
            return None
        lo, hi = min(rows, key=lambda r: r[1]), max(rows, key=lambda r: r[1])
        gap = q.shown(j, round(hi[1] - lo[1], 6))
        return tell(lead + say(f"{dict(q.criteria)[j]} 차이는 {gap}입니다({hi[0]} {q.shown(j, hi[1])}, {lo[0]} {q.shown(j, lo[1])}).", f"The difference in {dict(q.criteria)[j]} is {gap} ({hi[0]} {q.shown(j, hi[1])}, {lo[0]} {q.shown(j, lo[1])})."))
    if by is not None and (_THE.search(t) or inquiry._asks(t)):
        j, less = by
        rows = [r for r in q.column(j) if r[0] in pick]
        if len(rows) < 2:
            return None
        names, of = compare.best(rows, less), dict(q.criteria)[j]
        shown = ", ".join(f"{x} {q.shown(j, v)}" for x, v in sorted(rows, key=lambda r: r[1] if less else -r[1]))
        if len(names) == len(rows):
            return tell(lead + say(f"{i18n.josa(of, '이/가')} 모두 {q.shown(j, rows[0][1])}로 같습니다.", f"They are the same: {q.shown(j, rows[0][1])}."))
        return tell(lead + say(f"{', '.join(names)}입니다. {of} 순서로 {shown}입니다.", f"{i18n.join(names, 'en')}. By {of}: {shown}."))
    if _BETTER.search(t):
        rows_ = []
        for j, of in q.criteria:
            attr, column = compare.ATTRIBUTES.get(q.kind(j)), q.column(j)
            if attr is not None and attr.less is not None and len(column) > 1:
                rows_.append((of, ", ".join(compare.best(column, attr.less))))
        if not rows_:
            return None
        same = len({w for _, w in rows_}) == 1
        return tell(lead + say(f"{', '.join(f'''{i18n.josa(k, '은/는')} {v}''' for k, v in rows_)} 쪽이 낫습니다." + ("" if same else " 무엇이 더 중요한지에 따라 고르시면 됩니다."),
                               f"Better by {', '.join(f'{k}: {v}' for k, v in rows_)}." + ("" if same else " It depends on which matters more to you.")) + "\n" + grid(q, say))
    return None


def grid(q: _Sheet, say: Any) -> str:
    from . import tables
    rows = [[x, *(q.shown(j, q.cells[i, j]) if (i, j) in q.cells else "-" for j, _ in q.criteria)] for i, x in q.options]
    return tables._grid([say("선택지", "Option"), *(of for _, of in q.criteria)], rows, (False, *(True for _ in q.criteria)))


__all__ = ["answer", "grid"]
