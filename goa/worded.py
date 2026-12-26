"""A message with the names and numbers of the work there is marked, so that a whole sentence can be read by its grammar.

"견적 수량 30개로 하고 급여는 기본급 350만원으로" becomes "①의 ② ③로 하고 ④는 ⑤ ⑥으로", where each mark is one private-use
character that stands for a piece of work, an item of a list, an input, a result, a number, or a factor ("두 배"). `goa.edits` reads
changes from it and `goa.confirm` questions. A name or number that is said is a mark or is left in the text, so nothing that was
said can be passed over: a reader that does not match every character reads nothing."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Tuple

from . import inquiry, lists, specskill
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent

MAX_CHARS = 400
JOB, ITEM, FIELD, RESULT, NUM, TIMES = "[\ue000-\ue03f]", "[\ue040-\ue0ff]", "[\ue100-\ue1ff]", "[\ue200-\ue27f]", "[\ue280-\ue3ff]", "[\ue400-\ue4ff]"
_FROM = {JOB: 0xE000, ITEM: 0xE040, FIELD: 0xE100, RESULT: 0xE200, NUM: 0xE280, TIMES: 0xE400}
_UNIT = lazy(r"\s?(?:(?P<won>원(?!래|가)|won\b|krw\b)|(?P<pct>%p?|퍼센트|프로(?![가-힣]{2})|percent\b)|(?P<time>개월|시간|주일|일간?(?!정)|년|달(?!러)|months?\b|hours?\b|days?\b|weeks?\b|years?\b)"
             r"|(?P<cnt>개|대(?!신)|명|장|권|병|잔|박스|상자|세트|벌|켤레|자루|통|팩|봉지|건|units?\b|pcs\b|pieces?\b|boxes\b|sets?\b|people\b))")
_FACTOR = lazy(r"(?P<n>\d{1,4}(?:\.\d{1,2})?|한|두|세|네|다섯|열)\s?배(?=로|까지|만큼|\s|$|가|를)|(?P<half>절반|반값|(?<![가-힣])반(?=으로)|\bhalf(?: of)?\b)|(?P<den>\d{1,3})\s?분의\s?(?P<num>\d{1,3})(?=으로|로|만|을|를|\s|$)|(?P<part>\b(?:(?:a|one)[ -](?:third|quarter|half)|(?:two|three)[ -](?:thirds|quarters))\b)|(?P<two>\b(?:twice|double)\b)|(?P<three>\btriple\b)|\b(?P<en>\d{1,3}|two|three|four|five) times\b")
_KO_N = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "열": 10, "two": 2, "three": 3, "four": 4, "five": 5}
_PART_WORDS = {"third": 3, "quarter": 4, "half": 2}
# "두 번째 항목", "제일 비싼 거", "the second one": an item called by its place or its price
_BY_PLACE = lazy(r"(?:(?P<ko>첫|두|세|네|다섯|여섯) ?번째|(?P<last>마지막))\s?(?:항목|거|것|품목|물건|상품|줄)(?![가-힣]{3})|\b(?:the )?(?P<en>first|second|third|fourth|fifth|last) (?:one|item|line|product)\b")
_BY_PRICE = lazy(r"(?:제일|가장)\s*(?P<ko>비싼|싼|저렴한)\s?(?:항목|거|것|품목|물건|상품)(?![가-힣]{3})|\b(?:the )?(?P<en>most expensive|priciest|cheapest) (?:one|item|line|product)\b")
_PLACES = {"첫": 0, "두": 1, "세": 2, "네": 3, "다섯": 4, "여섯": 5, "first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4, "last": -1}
_DAY_WORDS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "일주일": 7, "보름": 15}
_DAY = lazy(r"(?<![가-힣])(?:하루|이틀|사흘|나흘|닷새|엿새|일주일|보름)")
# names a value goes by beside its label and keywords
_MORE_NAMES = {"total": ("총액", "총 금액", "총금액", "합계 금액", "합계", "총합", "총합계", "grand total", "total"), "net": ()}
_SAVED_NET = ("총액", "총 금액", "만기액", "만기 금액", "받는 돈")
_MONTHLY = lazy(r"(?<![가-힣\d])월(?=\s?\d[\d,.]*\s?(?:천|백|십)?만?\s?원)")     # "월 70만원으로"
_PAY_NET = ("실수령액", "실수령", "세후 금액", "세후", "net pay", "take-home pay")
_NO_NAME = frozenset(("each", "per unit", "% off", "base", "tax", "over"))
_FIELDS = {"q": ("수량", "개수", "갯수", "number of", "quantity of", "quantity", "qty", "count", "number"), "u": ("단가", "가격", "개당 가격", "unit price", "price"),
           "a": ("금액", "비용", "amount", "cost"), "d": ("기간", "일수", "days", "duration")}


class Name(NamedTuple):
    job: Any            # inquiry.Job
    cid: str            # a claim id, "" for the work itself; the field letter of a list for a field word
    item: int = 0       # the item of a list it is


class Number(NamedTuple):
    value: Any
    unit: str           # "won", "pct", "cnt", "time" or ""
    word: str           # how it was written
    money: bool         # it can only be an amount of money


class Said(NamedTuple):
    text: str                         # the marked message, lowercased
    at: List[int]                     # where each character of it was in the message
    names: Dict[str, List[Name]]      # mark -> what it can stand for
    numbers: Dict[str, Number]
    factors: Dict[str, Any]
    jobs: List[Any]

    def words(self, message: str, a: int, b: int) -> str:
        """The part of the message that `text[a:b]` was made from."""
        return message[self.at[a]:self.at[b] if b < len(self.at) else len(message)].strip(" ,.;\n")

    def field_names(self) -> List[str]:
        return [x for x in self.names if FIELD[1] <= x <= FIELD[3]]


def _named(name: str) -> str:
    edge = (r"(?<![a-z])", r"(?![a-z])") if re.search(r"[a-z]", name) else ("", "")
    return edge[0] + re.escape(name) + edge[1]


def _plurals(name: str) -> Tuple[str, ...]:
    return (name, name[:-1]) if re.fullmatch(r"[a-z ]{3,}[^s]s", name) else (name, name + "s") if re.fullmatch(r"[a-z ]{3,}", name) else (name,)


def _vocabulary(jobs: List[Any]) -> Dict[str, List[Tuple[str, Name]]]:
    """Every word that names something of `jobs` -> what it names."""
    out: Dict[str, List[Tuple[str, Name]]] = {}

    def put(kind: str, word: Any, name: Name) -> None:
        w = str(word or "").lower().strip()
        if len(w) > 1 and not any(x == (kind, name) for x in out.get(w, ())):
            out.setdefault(w, []).append((kind, name))

    for job in jobs:
        skill = job.skill
        listed = isinstance(skill, lists.ListSkill)
        for w in skill.triggers:
            put(JOB, w, Name(job, ""))
        if listed:
            for i, x in skill.items:
                for w in _plurals(x.lower()):
                    put(ITEM, w, Name(job, "", i))
            for f, words in _FIELDS.items():
                if any(re.fullmatch(re.escape(skill.name) + rf"\.{f}\d+", x["id"]) for x in skill.inputs):
                    for w in words:
                        put(FIELD, w, Name(job, f))
        for x in skill.inputs:
            if listed and re.search(r"\.[a-z]+\d+(?:x\d+)?$", x["id"]):
                continue
            lab = x.get("label")
            for w in {*(lab.values() if isinstance(lab, dict) else [lab]), *x.get("keywords", ())}:
                if w and str(w).lower() not in specskill.UNITS and str(w).lower() not in _NO_NAME:
                    put(FIELD, re.sub(r"\s*\(%\)$", "", str(w)), Name(job, x["id"]))
        for cid in skill.work:
            if listed and re.search(r"\.[a-z]\d+$", cid):
                continue
            for w in {*skill.names(cid), *(_MORE_NAMES["total"] if cid.endswith(".total") else ()), *(_PAY_NET if cid == "payroll.net" else ()), *(_SAVED_NET if cid == "deposits.net" else ())}:
                put(RESULT, w, Name(job, cid))
    return out


def _pointed(m: "re.Match[str]", jobs: List[Any]) -> Optional[Name]:
    """The item "두 번째 항목" or "the most expensive item" points at, in the only list there is."""
    held = [j for j in jobs if isinstance(j.skill, lists.ListSkill)]
    if len(held) != 1:
        return None
    job, g = held[0], m.groupdict()
    if "last" in g:
        k = -1 if g["last"] else _PLACES[g["ko"] or g["en"]]
        return Name(job, "", job.skill.items[k][0]) if k < len(job.skill.items) else None
    p = job.skill.name + "."
    price = {i: next((c.value for f in "ua" for c in [job.state.get(f"{p}{f}{i}")] if c is not None), None) for i, _ in job.skill.items}
    if any(type(v) not in (int, float) for v in price.values()):
        return None
    best = (min if (g["ko"] or g["en"]) in ("싼", "저렴한", "cheapest") else max)(price.values())
    at = [i for i, v in price.items() if v == best]
    return Name(job, "", at[0]) if len(at) == 1 else None


def read(a: "Agent", message: str) -> Optional[Said]:
    """`message` with its marks, None when there is no work it could be about."""
    if not a.n or len(message) > MAX_CHARS:
        return None
    jobs = [j for j in a._jobs() if isinstance(j.skill, SpecSkill) and not j.skill.name.startswith("own")]
    if not jobs:
        return None
    key = (message, [(j.skill.name, j.ref, a.repo.rev(j.ref)) for j in jobs])   # several readers ask about one message
    if a._worded is None or a._worded[0] != key or any(x.skill is not y.skill for x, y in zip(a._worded[1].jobs, jobs)):
        a._worded = (key, mark(message, jobs))
    return a._worded[1]


def mark(message: str, jobs: List[Any]) -> Said:
    t = message.lower()
    if len(t) != len(message):   # a letter that grows in lower case would move every place after it
        t = message
    spots: List[Tuple[int, int, str, Any]] = []
    free = lambda x, y: all(y <= p or q <= x for p, q, _, _ in spots)  # noqa: E731
    for m in _FACTOR.finditer(t):
        g = m.groupdict()
        if g["den"] and not int(g["den"]):
            continue
        said = re.split(r"[ -]", g["part"]) if g["part"] else []
        n = {"a": 1, "one": 1, "two": 2, "three": 3}[said[0]] / _PART_WORDS[said[1].rstrip("s")] if said else int(g["num"]) / int(g["den"]) if g["den"] else 0.5 if g["half"] else 2 if g["two"] else 3 if g["three"] else _KO_N.get(g["n"] or g["en"]) or float(g["n"] or g["en"])
        spots.append((m.start(), m.end(), TIMES, n))
    for m in [*_BY_PLACE.finditer(t), *_BY_PRICE.finditer(t)]:
        hit = _pointed(m, jobs)
        if hit is not None and free(*m.span()):
            spots.append((*m.span(), ITEM, [hit]))
    words = _vocabulary(jobs)
    for w in sorted((w for w in words if w in t), key=lambda w: (-len(w), w)):
        for m in re.finditer(_named(w), t):
            if free(*m.span()):
                kinds = {k for k, _ in words[w]}
                kind = next(k for k in (ITEM, FIELD, RESULT, JOB) if k in kinds)
                if kind != JOB and JOB in kinds:   # "월급" begins a payslip and is an input of severance pay
                    kind = FIELD if FIELD in kinds else kind
                spots.append((*m.span(), kind, [n for k, n in words[w] if k == kind]))
    monthly = [Name(j, x["id"]) for j in jobs for x in j.skill.inputs if "매월" in x.get("keywords", ())]
    for m in _MONTHLY.finditer(t) if monthly else ():
        if free(*m.span()):
            spots.append((*m.span(), FIELD, monthly))
    blank = list(t)
    for x, y, _, _ in spots:
        blank[x:y] = "·" * (y - x)
    left = "".join(blank)
    left = re.sub(r"에서|\bfrom\b", lambda m: "·" * len(m.group()), left)   # the value there was is a number that was said too
    for m in _DAY.finditer(left):
        spots.append((*m.span(), NUM, Number(_DAY_WORDS[m.group()], "time", m.group(), False)))
        left = left[:m.start()] + "·" * (m.end() - m.start()) + left[m.end():]
    every = specskill._tokens(left)
    apart = [n for n, _ in specskill._raw_tokens(left)] if any(n.value is None for n in every) else []   # "10부터 50까지" is two numbers here
    for n in [x for x in every if x.value is not None] + [x for x in apart if any(y.value is None and y.start <= x.start < y.end for y in every)]:
        if n.value is None or not free(n.start, n.end) or n.value != n.value:
            continue
        u = _UNIT.match(left, n.end)
        unit = u.lastgroup or "" if u else ""
        said = left[n.start:n.end]
        money = unit == "won" or n.currency == "KRW" or not unit and bool(re.search(r"[천만억]$", said))
        spots.append((n.start, u.end() if u else n.end, NUM, Number(n.value, "won" if money else unit, left[n.start:u.end() if u else n.end].strip(), money)))
    out, at, last = [], [], 0      # type: List[str], List[int], int
    names, numbers, factors = {}, {}, {}   # type: Dict[str, List[Name]], Dict[str, Number], Dict[str, Any]
    count = dict.fromkeys(_FROM, 0)
    for x, y, kind, what in sorted(spots, key=lambda s: s[0]):
        c = chr(_FROM[kind] + count[kind])
        if not kind[1] <= c <= kind[3]:
            break
        count[kind] += 1
        out.append(t[last:x] + c)
        at += [*range(last, x), x]
        last = y
        (numbers if kind == NUM else factors if kind == TIMES else names)[c] = what
    out.append(t[last:])
    at += range(last, len(t))
    return Said("".join(out), at, names, numbers, factors, jobs)


def quote(job: Any) -> bool:
    """Whether the work is a quote: of a quantity and a price, or of several items."""
    return job.skill.name == "invoice" or getattr(job.skill, "kind", "") == lists.QUOTE


def state_of(job: Any) -> Any:
    """The state of `job` with all of its work done, in memory."""
    return inquiry._finish(job.skill, job.state.copy()) if job.ref != "main" else job.state


__all__ = ["FIELD", "ITEM", "JOB", "NUM", "RESULT", "TIMES", "Name", "Number", "Said", "mark", "quote", "read", "state_of"]
