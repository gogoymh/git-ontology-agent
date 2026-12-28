"""Which input an amount with a unit is for, and the amount in the unit that input is counted in.

`readings` tells it for one spec skill: "1시간 30분" of a meeting is 1.5 of `meetingcost.hours`, "1m 75cm" of a BMI 175 of `bmi.height`,
"30cm x 30cm" of a tile 0.09 of `tiles.tile`. The name right before an amount decides, then the name right after it, then what it
measures when one input alone is counted that way. An amount of another kind ("키 72kg") or of no one size ("몇 년") is given to the
input it was said for with why it cannot be stored. `restate` writes the amounts of a message about work there is in the unit of
their inputs, so every reader of a correction, a what-if or a question sees "1.5시간"; the request keeps the words that were sent."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, log, quantity
from .patterns import lazy
from .quantity import Measure, Quantity

_log = log.get("restated")
MAX_CHARS = 2000
YEARLY = "%/year"      # the measure of a rate that is said for a year

_NUM = r"(?<![\d.,])\d{1,3}(?:\.\d{1,6})?"
_MONTHLY = lazy(rf"(?:매월|매달|한\s?달에|달마다|(?<![가-힣])월)\s?(?P<n>{_NUM})\s?(?:%|퍼센트|프로)(?!\s?[p포])|(?P<n2>{_NUM})\s?(?:%|percent)\s(?:(?:a|per|each|every)\smonth|monthly)(?![a-z])|(?P<n3>{_NUM})\s?%\s?/\s?mo(?:nth)?(?![a-z])"
                rf"|\bmonthly (?P<n4>{_NUM})\s?(?:%|percent)")
_ANNUAL = lazy(rf"(?<![가-힣])연\s?(?P<ko>{_NUM})%|(?P<en>{_NUM})%\s(?:per (?:year|annum)|a year|annually|yearly)(?![a-z])")
_TIMES = lazy(r"\s?(?:x|×|\*|by|곱하기)\s?")
_WIDE = lazy(r"(?:가로|폭|너비)\s?$")
_HIGH = lazy(r"\s?(?:,|이고|에)?\s?(?:세로|높이|길이)\s?")
_BARE_SIDE = lazy(rf"({_NUM})\s?(?:x|×|\*|by|곱하기)\s?$")
_RANGE = lazy(r"\s?[~〜∼～–—-]\s?|\s(?:or|to)\s|\s?(?:에서|부터)\s?|\s?(?:이나|아니면|또는|혹은)\s")
_RANGE_LEAD = lazy(r"(?<![\d.,/-])\d[\d.,]{0,12}(?:\s?[~〜∼～–—-]\s?|\s(?:to|or)\s|\s?(?:에서|부터|아니면|또는)\s?)$")
_MOVED = lazy(r"\s?(?:으로|로)(?![가-힣])")
_DROPPED = lazy(r"\s?(?:이|가|은|는|을|를)?\s?(?:말고|아니라|아니고|대신)")
_NOT = lazy(r"(?:\bnot|\binstead of|\brather than)\s$")
_WHEN = lazy(r"\s?(?:뒤|후|전|이내|안에|만에)(?=[\s에,.]|$)|\s(?:later|ago|from now)\b")
_PART_OF = lazy(r"(?:하루에?|매일|일일|매주|주|일주일에|한 ?주에|매월|매달|월|한 ?달에|리터당|every|each)\s?$")
_EACH = lazy(r"\s?(?:씩|마다|당(?![가-힣]))|\s(?:a|per|each|every)\s(?:day|week|month|year|hour|liter|litre|l)\b|\s?/\s?(?:day|week|month|일|주|월|l|리터)")
_NEAR = lazy(r"[^\d,;\n:]{0,16}|\s?[:=]\s?")
_AFTER = lazy(r"\s?(?:of\s|의\s?|동안\s?|짜리\s?|간\s?)?")
_ASKS = lazy(r"[?？]|야\W*$|까\W*$|인가|인지|알려|얼마|예요|이에요|입니까")
_TAKEN_BACK = lazy(r"아니|아냐|\bno\b|\bactually\b|\bi mean\b|\bsorry\b|\bwait\b")


class Reading(NamedTuple):
    start: int
    end: int
    said: str
    cid: str
    value: Any             # in the unit of the input; None with why
    why: str               # "", "unit" or "unreadable"
    plain: bool            # it is said in the unit of the input already: readers of a plain number take it
    named: bool            # a name of the input stands beside it
    measure: Optional[Measure]


def base_unit(item: Dict[str, Any]) -> Optional[Measure]:
    """An explicit base unit, or the unit already named in an older spec."""
    declared = item.get("measure")
    if declared:
        return quantity.measure(declared)
    if item.get("parse") != "number":
        return None
    label = item.get("label", "")
    labels = label.values() if isinstance(label, dict) else (label,)
    by_label = {unit for lab in labels for word in re.findall(r"\(([^()]*)\)$", str(lab))
                if (unit := quantity.measure(word)) is not None}
    if len(by_label) == 1:
        return next(iter(by_label))
    if item.get("metres") in (1, 100):
        return quantity.measure("cm" if item["metres"] == 100 else "m")
    names = [name for key in ("units", "counts") if isinstance(item.get(key), (list, tuple))
             for name in item[key] if isinstance(name, str)]
    by_alias = {quantity.measure(name) for name in names}
    if len(by_alias) == 1 and None not in by_alias:
        return next(iter(by_alias))
    convert = item.get("convert")
    if isinstance(convert, dict) and convert:
        bases = set()
        for name, ratio in convert.items():
            unit = quantity.measure(name) if isinstance(name, str) else None
            if unit is None or not (isinstance(ratio, list) and len(ratio) == 2
                                    and all(type(n) in (float, int) and 0 < n < float("inf") for n in ratio)):
                return None
            bases.add((unit.kind, unit.size * Fraction(str(ratio[1])) / Fraction(str(ratio[0]))))
        if len(bases) == 1:
            kind, size = next(iter(bases))
            return next((Measure(kind, size, name) for name, amount, _, _ in quantity.TABLE[kind] if amount == size), None)
    return None


def measured(skill: Any) -> Dict[str, Measure]:
    """Input id -> the unit it is counted in, for the inputs of `skill` that have one."""
    got = getattr(skill, "_measures", None)
    if got is None:
        rows = [(i["id"], base_unit(i)) for i in getattr(skill, "inputs", ())]
        got = {cid: m for cid, m in rows if m is not None}
        skill._measures = got
    return got


def _tidy(v: Fraction) -> Any:
    x = float(f"{float(v):.12g}")
    return int(x) if x.is_integer() else x


def in_unit(item: Dict[str, Any], q: Quantity, to: Optional[Measure] = None) -> Any:
    """The amount as a value of the input `item`, or None when the input cannot be counted from it."""
    to = to or quantity.measure(item["measure"])
    if to is None:
        return None
    got = quantity.into(q, to)
    if got is None and "span" in q.sizes and item.get("convert"):   # "1년 반" of an input counted in days: the days its spec gives a year and a month
        rows = {quantity.UNITS[w.lower()][0][2]: Fraction(repr(r[0])) / Fraction(repr(r[1])) for w, r in item["convert"].items() if w.lower() in quantity.UNITS}
        months, years = q.sizes["span"], 0
        if any(name == "년" for _, _, name in quantity.UNITS.get(q.unit, ())) and "년" in rows:
            years, months = divmod(months, 12)
        if months and "개월" not in rows:
            return None
        got = years * rows.get("년", 0) + months * rows.get("개월", 0)
    return None if got is None else _tidy(got)


def _sides(qs: List[Quantity], t: str) -> List[Quantity]:
    """Two lengths multiplied as one area: "30cm x 30cm", "11 m by 6 m", "가로 11m 세로 6m", "4 x 5 m"."""
    out: List[Quantity] = []
    k = 0
    while k < len(qs):
        a = qs[k]
        b = qs[k + 1] if k + 1 < len(qs) else None
        if "length" in a.sizes:
            one = _BARE_SIDE.search(t[max(0, a.start - 24):a.start]) if a.number else None
            wide = _WIDE.search(t[max(0, a.start - 6):a.start])
            if b is not None and "length" in b.sizes and (_TIMES.fullmatch(t[a.end:b.start]) or wide and _HIGH.fullmatch(t[a.end:b.start])):
                start = a.start - len(wide.group()) if wide else a.start
                out.append(Quantity(start, b.end, t[start:b.end], {"area": a.sizes["length"] * b.sizes["length"] * 121 / 10 ** 6}, "㎡", ("area",), False))
                k += 2
                continue
            if one:
                other = Fraction(one.group(1)) * a.sizes["length"] / a.number
                start = a.start - len(one.group())
                out.append(Quantity(start, a.end, t[start:a.end], {"area": other * a.sizes["length"] * 121 / 10 ** 6}, "㎡", ("area",), False))
                k += 1
                continue
        out.append(a)
        k += 1
    return out


def _settle(qs: List[Quantity], t: str) -> List[Quantity]:
    """Without what is taken back or was before ("2시간 말고 3시간", "from 1 hour to 2 hours"); a range is one amount of no one size."""
    out: List[Quantity] = []
    k = 0
    while k < len(qs):
        q = qs[k]
        k += 1
        if _DROPPED.match(t, q.end) or _NOT.search(t[max(0, q.start - 14):q.start]) or _WHEN.match(t, q.end):
            continue
        if k < len(qs) and _RANGE.fullmatch(t[q.end:qs[k].start]) and set(q.kinds) & set(qs[k].kinds):
            b, gap = qs[k], t[q.end:qs[k].start].strip()
            if gap in ("에서", "to") and (_MOVED.match(t, b.end) or re.search(r"\bfrom\s$", t[:q.start])):
                continue      # moved away from the first
            q = Quantity(q.start, b.end, t[q.start:b.end], {}, q.unit, tuple(x for x in q.kinds if x in b.kinds), False)
            k += 1
        else:
            lead = _RANGE_LEAD.search(t[max(0, q.start - 20):q.start])
            if lead:
                if re.search(r"에서\s?$", lead.group()) and _MOVED.match(t, q.end) or re.search(r"\bfrom\s$", t[:q.start - len(lead.group())]):
                    pass
                else:
                    start = q.start - len(lead.group())
                    q = Quantity(start, q.end, t[start:q.end], {}, q.unit, q.kinds, False)
        out.append(q)
    return out


def _plain(q: Quantity, value: Any) -> bool:
    if value is None or not q.single or q.number is None or not re.match(r"\d|시속\s?\d", q.said) or re.search(r"-|half|1/2|간$", q.said):
        return False
    return _tidy(q.number) == value and not re.search(r"\d\s?m$", q.said)


def readings(skill: Any, t: str) -> List[Reading]:
    """What the amounts of `t` (lowercased) say of the inputs of `skill`, in order; each input is given one amount at most."""
    units = measured(skill)
    if not units and not getattr(skill, "_percents", None) or len(t) > MAX_CHARS:
        return []
    found = quantity.find(t)
    rates = _rates(skill, t)
    if not units:
        found = [q for q in found if q.kinds and all(kind in quantity.MEASURED for kind in q.kinds)]
    if not found:
        return rates
    kinds = {m.kind for m in units.values()}
    found = _settle([q for q in found if not _scaled_money(q, t)], t)
    if "area" in kinds and "length" not in kinds:
        found = _sides(found, t)
    from .specskill import _keyword_hits
    names = [(a, b, cid) for a, b, cid, unit in _keyword_hits(t, skill._num_keywords)
             if (not unit or t[a:b] in {name.lower() for name in skill.names(cid)})
             and not any(q.start < b and a < q.end for q in found)]
    found = [q for q in found if q.unit != "m" or not any(
        skill._home(cid) and end <= q.start and q.start - end <= 16 and _NEAR.fullmatch(t[end:q.start])
        for _, end, cid in names)]
    asks = bool(_ASKS.search(t))
    out: List[Reading] = []
    said_of = {}   # type: Dict[int, Tuple[str, bool]]
    for k, q in enumerate(found):
        near = _named(names, found, k, t, units, skill)
        if near:
            said_of[k] = (near, True)
    taken = {cid for cid, _ in said_of.values()}
    has_shift = any("time" in q.sizes and not _calendar_size(q) and _per_shift(q, t) for q in found)
    sure = {k: [x for x in kinds if quantity.fits(q, Measure(x, Fraction(1), ""))] for k, q in enumerate(found)}
    for kind in sorted(kinds, key=lambda x: (not any(v == [x] for v in sure.values()), x)):     # "72킬로에 1미터 75": what can only be a length first
        free = [cid for cid, m in units.items() if m.kind == kind and cid not in taken]
        rest = [k for k, q in enumerate(found) if k not in said_of and quantity.fits(q, Measure(kind, Fraction(1), "")) and _own(q, t, found)]
        rest += [k for k, q in enumerate(found) if kind == "time" and k not in said_of and k not in rest and "span" in q.kinds and any(skill._items[c].get("convert") for c in free) and _own(q, t, found)]
        if (has_shift or not skill.owns(t)) and kind == "time" and free and all(units[cid].size < 86400 for cid in free):
            # Calendar days beside working hours often say how many shifts there are.
            rest = [k for k in rest if not _calendar_size(found[k])]
        rest.sort(key=lambda k: (len(sure[k]) > 1, k))
        if len(free) > 1:       # "바닥 10평": a word of the longer name of one of them
            for k in list(rest):
                cid = _hinted(skill, free, t[found[k - 1].end if k else 0:found[k].start])
                if cid:
                    said_of[k] = (cid, True)
                    free.remove(cid)
                    rest.remove(k)
        if kind == "length" and len(free) > 1 and 1 < len(rest) <= len(free):
            said_of.update({k: (cid, False) for k, cid in zip(rest, free)})
        elif len(free) == 1 and rest:
            said_of[rest[0]] = (free[0], False)
    for k, q in enumerate(found):
        if k not in said_of:
            continue
        cid, named = said_of[k]
        m = units.get(cid)
        value = in_unit(skill._items[cid], q, m) if m is not None and q.sizes else None
        why = "" if value is not None else "unreadable" if not q.sizes and m is not None and quantity.fits(q, m) else "unit"
        if why == "unreadable" and asks and "몇" in q.said or why == "unit" and not named:
            continue
        before = next((x for x in out if x.cid == cid), None)
        if before is not None:
            if not _TAKEN_BACK.search(t[before.end:q.start]):
                continue
            out.remove(before)
        out.append(Reading(q.start, q.end, q.said, cid, value, why, _plain(q, value), named, m))
    return sorted(out + rates)


def _scaled_money(q: Quantity, t: str) -> bool:
    return q.unit == "m" and (bool(re.search(r"(?:₩|krw\s|\$|€|£|¥)$", t[:q.start])) or
                              bool(re.match(r"\s?(?:won|krw|dollars?)\b", t[q.end:])))


def _hinted(skill: Any, among: Sequence[str], lead: str) -> str:
    """The one input of `among` with a word of its name in the clause that leads to an amount."""
    lead = re.split(r"[,;:\n]", lead)[-1]
    words = {cid: {w for n in skill.names(cid) for w in re.sub(r"\([^)]*\)", " ", n.lower()).split() if len(w) > 1 and w not in ("of", "one", "the")} for cid in among}
    hits = [cid for cid, ws in words.items() if any(w in lead and not any(w in o for c, o in words.items() if c != cid) for w in ws)]
    return hits[0] if len(hits) == 1 else ""


def _calendar_size(q: Quantity) -> bool:
    return any(kind == "time" and size >= 86400 for kind, size, _ in quantity.UNITS.get(q.unit, ()))


def _per_shift(q: Quantity, t: str) -> bool:
    return bool(_PART_OF.search(t[max(0, q.start - 8):q.start]) or _EACH.match(t, q.end))


def _own(q: Quantity, t: str, found: Sequence[Quantity]) -> bool:
    """Whether an amount without a name may be the whole of an input: "하루 6시간" and "2 hours a day" are a part of one."""
    if _per_shift(q, t):
        return False
    if "people" in q.kinds and "time" in q.kinds and q.single:      # "10분이 두 시간": people, when another amount is the time
        return not any(x is not q and "time" in x.sizes and "people" not in x.kinds for x in found)
    return True


def _named(names: Sequence[Tuple[int, int, str]], found: Sequence[Quantity], k: int, t: str, units: Dict[str, Measure], skill: Any) -> str:
    """The input whose name stands beside the amount: right before it in its clause, else right after it when it can take it."""
    q = found[k]
    low = found[k - 1].end if k else 0
    before = [n for n in names if low <= n[1] <= q.start and q.start - n[1] <= 16]
    if before:
        a, b, cid = before[-1]
        same = {c for x, y, c in names if (x, y) == (a, b)}
        gap = t[b:q.start]
        if len(same) > 1:
            fit = [c for c in same if c in units and quantity.fits(q, units[c])]
            cid = fit[0] if len(fit) == 1 else ""
        if cid and _NEAR.fullmatch(gap):
            if cid in units:
                if units[cid].kind == "time" and (units[cid].size >= 86400) != _calendar_size(q) and _per_shift(q, t):
                    return ""
                return cid if quantity.fits(q, units[cid]) or len(gap.split()) <= 1 and not _more(t, q) or "span" in q.kinds and units[cid].kind == "time" else ""
            return cid if len(gap.split()) <= 1 and not _more(t, q) and foreign(skill, cid, q) else ""
    high = found[k + 1].start if k + 1 < len(found) else len(t)
    after = next((n for n in names if q.end <= n[0] < high and _AFTER.fullmatch(t[q.end:n[0]])), None)
    if after is not None and after[2] in units and quantity.fits(q, units[after[2]]) and not re.match(r"[^,;\n\d]{0,12}\d", t[after[1]:]):
        return after[2]
    return ""


def foreign(skill: Any, cid: str, q: Quantity) -> bool:
    """Whether an input that has no unit of its own can still not be the amount: a rate of 5 years, 45 kg of people."""
    if quantity.MONEY in q.kinds or not set(q.kinds) <= set(quantity.MEASURED) or re.search(r"\d\s?[mk]$", q.said) or cid.startswith("own"):
        return False
    from .converted import kinds_of
    return cid in skill._percents or bool(skill._home(cid)) or kinds_of(skill._items[cid]) == {"people"}


def _more(t: str, q: Quantity) -> bool:
    """Whether another number follows in the clause of `q`: the name before it is then of that one."""
    return re.match(r"[^,;\n\d]{0,40}\d", t[q.end:]) is not None


def _rates(skill: Any, t: str) -> List[Reading]:
    """"월 0.5%" of a rate that is told for a year: twelve times as much."""
    yearly = [i["id"] for i in getattr(skill, "inputs", ()) if i.get("measure") == YEARLY]
    if len(yearly) != 1 or "%" not in t and "퍼센트" not in t and "프로" not in t and "percent" not in t:
        return []
    monthly = _MONTHLY.search(t)
    m = monthly or _ANNUAL.search(t)
    if m is None:
        return []
    cid, words = yearly[0], dict(skill._num_keywords)
    lead = t[max(0, m.start() - 20):m.start()]
    other = [w for c, ws in words.items() if c != cid and c in skill._percents for w in ws if len(w) > 1 and w not in ("퍼센트", "프로", "percent")]
    if any(re.search(re.escape(w) + r"[^\d,;\n]{0,8}$", lead) for w in other):
        return []
    n = Fraction(next(g for g in m.groups() if g))
    return [Reading(m.start(), m.end(), m.group(), cid, _tidy(n * (12 if monthly else 1)), "", False, True, None)]


def note(r: Reading) -> Tuple[str, str]:
    """(Korean, English) of what an amount was read as."""
    said = " ".join(r.said.split())
    if r.measure is None:
        n = i18n.number(r.value)
        return f"{i18n.josa(said, '은/는')} 연 {n}%로 계산했습니다.", f"I took {said} as {n}% a year."
    if r.measure.kind == "area":
        metres = quantity.measure("m")
        sides = [quantity.into(q, metres) for q in quantity.find(r.said) if "length" in q.sizes]
        if len(sides) == 2:
            first, second = [i18n.number(float(side)) for side in sides]
            return (f"{first}m × {second}m로 넓이를 {quantity.say(r.value, r.measure, True, True)}로 계산했습니다.",
                    f"{first} m × {second} m is an area of {quantity.say(r.value, r.measure, False, True)}.")
    return (f"{i18n.josa(said, '은/는')} {i18n.josa(quantity.say(r.value, r.measure, True, True), '으로/로')} 계산했습니다.",
            f"I took {said} as {quantity.say(r.value, r.measure, False, True)}.")


def told(r: Reading) -> bool:
    """Whether the answer has to say how the amount was read: it was in another unit, and not only in other words for the same one."""
    if r.value is None or r.plain:
        return False
    if r.measure is None:
        return bool(_MONTHLY.fullmatch(r.said))
    qs = quantity.find(r.said)
    return not (len(qs) == 1 and qs[0].single and qs[0].number is not None and _tidy(qs[0].number) == r.value)


def written(r: Reading, ko: bool, before: str) -> str:
    """The amount as the readers of a plain number take it."""
    if r.measure is None:
        return quantity.written(Fraction(repr(r.value))) + "%"
    text = quantity.say(Fraction(repr(r.value)), r.measure, ko)
    if ko and text.startswith("시속 ") and re.search(r"(?:시속|속도|속력)(?:은|는|을|를|이|가)?\s?$", before):
        text = text[3:] + "/h"
    return text


def _halves(t: str, ko: bool, taken: Sequence[Reading]) -> List[Tuple[int, int, str]]:
    """Amounts of time nobody took that are put together of two ("하루 6시간 30분"), as one number."""
    out = []
    for q in quantity.find(t):
        if q.single or not q.sizes or any(r.start < q.end and q.start < r.end for r in taken):
            continue
        kind = next((k for k in ("time", "span") if k in q.sizes), "")
        row = next((x for x in quantity.UNITS.get(q.unit, ()) if x[0] == kind), None)
        if row is not None:
            out.append((q.start, q.end, quantity.say(q.sizes[kind] / row[1], Measure(*row), ko)))
    return out


def _result_names(skill: Any, text: str) -> List[Tuple[int, int]]:
    from . import settled
    return [span for cid in skill.produces for name in skill.names(cid)
            if (span := settled._at(name.lower(), text)) is not None]


def restate(text: str, new: Sequence[Any], held: Sequence[Any], changes: bool) -> Tuple[str, List[Tuple[str, str]]]:
    """`text` with its amounts in the units of the inputs they are for, and what to tell about them. `new` is the work the message
    would begin, `held` the work there is, `changes` whether it asks for a change of it."""
    t = text.lower()
    if len(t) != len(text) or len(t) > MAX_CHARS or not (quantity.find(t) or _MONTHLY.search(t) or _ANNUAL.search(t)):
        return text, []
    ko = re.search(r"[가-힣]", text) is not None
    taken: List[Reading] = []
    notes: List[Tuple[str, str]] = []
    if not new or changes:
        by_name: Dict[Tuple[int, int], List[Reading]] = {}
        for skill in held:
            named_results = _result_names(skill, t)
            for r in readings(skill, t):
                if any(a <= r.start and r.end <= b for a, b in named_results):
                    continue
                if r.named:
                    by_name.setdefault((r.start, r.end), []).append(r)
        for rs in by_name.values():
            if len({r.cid for r in rs}) == 1:
                taken.append(rs[0])
        notes = [note(r) for r in taken if told(r)]
    put = [(r.start, r.end, written(r, ko, t[:r.start])) for r in taken if r.value is not None and not r.plain]
    if not taken:
        mine = [r for skill in new for r in readings(skill, t)]
        put = _halves(t, ko, mine) if new and not _ASKS.search(t) else []
    out, last = [], 0
    for a, b, words in sorted(put):
        if a >= last:
            out += [text[last:a], words]
            last = b
    if not out:
        return text, []
    out.append(text[last:])
    _log.info("%d amounts written in the unit of their inputs", len(put))
    return "".join(out), notes[:3]


def of(text: str, skills: Sequence[Any], jobs: Any) -> Tuple[str, List[Tuple[str, str]]]:
    """`restate` for a message to a conversation: `skills` it knows, and `jobs()` the work there is."""
    if len(text) > MAX_CHARS:
        return text, []
    t = text.lower()
    has_measure = any(kind in quantity.MEASURED for q in quantity.find(t) for kind in q.kinds)
    if not (has_measure or _MONTHLY.search(t) or _ANNUAL.search(t)):
        return text, []
    from . import calculator, settled, speech
    if calculator.converts(text):     # "1.75m는 몇 cm야?" is about no work
        return text, []
    new = [s for s in settled.owners(skills, text) if measurable(s)]
    changes = bool(settled.CHANGE.search(t) or speech.supposes(t))
    held = [j.skill for j in jobs() if measurable(j.skill)] if changes or not new else []
    return restate(text, new, held, changes)


def measurable(skill: Any) -> bool:
    return bool(measured(skill) or any(i.get("measure") == YEARLY for i in getattr(skill, "inputs", ())))


__all__ = ["YEARLY", "Reading", "in_unit", "measured", "note", "of", "readings", "restate", "told", "written"]
