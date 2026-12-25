"""Options with several attributes each: "노트북 비교: 맥북 200만원 1.2kg, 그램 170만원 1.1kg".

    A안은 비용 300만원 기간 2주, B안은 비용 200만원 기간 4주야. 뭐가 나아?
    Compare: Plan A costs 300 and takes 2 weeks, Plan B costs 200 and takes 4 weeks

`ATTRIBUTES` is the one table of what an attribute is called, which units it has, whether less or more of it is better, and
the adjectives that ask about it. A table is a list (goa.lists) whose items have a claim for each cell, `list1.v<i>x<j>`."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n
from .ontology import DECISION, FINDING
from .patterns import lazy
from .specskill import EXTRA

if TYPE_CHECKING:
    from .listkinds import Build


class Attribute(NamedTuple):
    ko: str
    en: str
    words: str                     # what it is called, as a pattern
    units: Dict[str, float]        # unit -> how many of the first unit it is
    less: Optional[bool]           # whether less of it is better; None when that is a matter of taste
    low: str                       # adjectives for little of it
    high: str


ATTRIBUTES: Dict[str, Attribute] = {
    "price": Attribute("가격", "price", r"비용|가격|금액|요금|월세|임대료|월 ?요금|월|연회비|값|견적|costs?|price[ds]?|fees?|rent", {"원": 1, "won": 1, "krw": 1, "달러": 1300, "$": 1300, "dollars": 1300}, True,
                       r"싸|싼|저렴|쌀|cheap\w*|less expensive|costs? less", r"비싸|비싼|비쌀|expensive|costly|costs? more"),
    "time": Attribute("기간", "time", r"기간|시간|소요 ?시간|일정|takes?|time|duration|lasts?", {"일": 1, "days": 1, "day": 1, "주": 7, "weeks": 7, "week": 7, "개월": 30, "달": 30, "months": 30, "month": 30, "시간": 1 / 24, "hours": 1 / 24, "hour": 1 / 24, "분": 1 / 1440, "minutes": 1 / 1440}, True,
                      r"빨리|빠르|빠른|짧|금방|fast\w*|quick\w*|soon\w*|shorter|shortest", r"오래|느리|느린|긴|길|slow\w*|longer|longest"),
    "weight": Attribute("무게", "weight", r"무게|중량|weighs?|weight", {"g": 1, "kg": 1000, "그램": 1, "킬로": 1000, "lbs": 453.592, "lb": 453.592}, True, r"가벼|가볍|light\w*", r"무거|무겁|heav\w*"),
    "area": Attribute("넓이", "area", r"넓이|면적|평수|크기|area|size", {"평": 1, "㎡": 0.3025, "m²": 0.3025, "제곱미터": 0.3025, "sqft": 0.0281}, False, r"좁|smaller|smallest", r"넓|bigger|biggest|larger|largest|spacious"),
    "data": Attribute("데이터", "data", r"데이터|data", {"mb": 1 / 1024, "gb": 1, "기가": 1, "tb": 1024}, False, r"적|less|least", r"많|more|most"),
    "distance": Attribute("거리", "distance", r"거리|통근|distance", {"km": 1, "m": 0.001, "miles": 1.609}, True, r"가깝|가까|close\w*|near\w*", r"멀|먼|far\w*"),
    "speed": Attribute("속도", "speed", r"속도|speed", {"mbps": 1, "gbps": 1000, "km/h": 1}, False, r"느리|느린|slow\w*", r"빠르|빠른|fast\w*"),
    "screen": Attribute("화면", "screen", r"화면|screen|display", {"인치": 1, "inches": 1, "inch": 1}, None, r"작|small\w*", r"크|큰|big\w*|larg\w*"),
    "score": Attribute("평점", "rating", r"평점|별점|점수|만족도|rating|score|rated", {"점": 1, "points": 1, "stars": 1}, False, r"낮|lower|lowest|worst", r"높|high\w*|best rated"),
    "warranty": Attribute("보증 기간", "warranty", r"보증 ?기간|보증|warranty", {"년": 1, "years": 1, "year": 1}, False, r"짧|shorter|shortest", r"긴|길|longer|longest"),
    "battery": Attribute("배터리", "battery", r"배터리|battery", {}, False, r"짧|shorter|shortest", r"오래|긴|길|longer|longest"),
    "seats": Attribute("인원", "seats", r"정원|좌석|수용 ?인원|인원|seats?|capacity", {"명": 1, "석": 1, "people": 1, "seats": 1}, False, r"적|fewer|smaller", r"많|more|bigger"),
}
_UNITS = sorted({u for x in ATTRIBUTES.values() for u in x.units}, key=len, reverse=True)
_CELL = lazy(rf"(?P<cash>[₩$])?(?P<n>{arith.AMOUNT})\s?(?P<unit>" + "|".join(re.escape(u) + (r"(?![a-z])" if u[-1].isalpha() and u.isascii() else "") for u in _UNITS) + r")?(?:짜리|쯤|정도|야|이야|입니다|이에요|예요)?", re.IGNORECASE)
_ASKS = lazy(r"[.,;]?\s*(?:이 ?(?:둘|중)\S*\s*)?(?:(?:둘 ?다 |서로 |좀 )?비교해 ?(?:줘|주세요|봐 ?줘)?|(?:이 ?중에?서? |둘 ?중에?(?:서)? )?(?:뭐가|어느 ?(?:게|것이|쪽이)|어디가|뭘|누가)\s*(?:더\s*)?(?:나아|낫|좋|괜찮|추천|골라|선택)[가-힣 ]*|which (?:one )?(?:is|would be) better|which (?:one )?should i (?:choose|pick|take)|compare (?:them|these))\W*$", re.IGNORECASE)
_HEAD = lazy(r"^\W*(?P<head>[^:：\n]{0,30}?(?:비교|compare|comparison|\bvs\b)[^:：\n]{0,12})\s*[:：]\s*(?P<body>.+)$", re.IGNORECASE | re.DOTALL)
_SPLIT = lazy(r",(?!\d)|[;\n]+|\.(?=\s|$)")
_TIES = r"(?:은|는|이|가|의|:|：|=)"


class Table(NamedTuple):
    options: List[str]
    criteria: List[str]
    values: List[List[Any]]     # by option, then by criterion; None where nothing was said
    units: List[str]


def kind_of(name: str, unit: str = "") -> str:
    """The attribute a column called `name`, counted in `unit`, is; "" for one this table does not know."""
    low = name.lower().strip()
    return next((k for k, x in ATTRIBUTES.items() if low and re.fullmatch(x.words, low)), "") or next((k for k, x in ATTRIBUTES.items() if low and re.search(rf"(?:^|\s)(?:{x.words})$", low)), "") or \
        next((k for k, x in ATTRIBUTES.items() if unit and unit.lower() in x.units), "")


def _tidy(x: str) -> str:
    return " ".join(x.split()).strip(" :：,-")


def cells(part: str) -> Tuple[str, List[Tuple[str, Any, str]]]:
    """(the option, [(attribute as said, amount, unit), ...]) of one part; ("", [...]) when it goes on with the one before."""
    out: List[Tuple[str, Any, str]] = []
    option, at = "", 0
    for m in _CELL.finditer(part):
        lead = _tidy(re.sub(r"^\s*(?:and|그리고|이고|고|에|with|at)\s+|^\s*(?:and|with)\s*$", " ", part[at:m.start()]))
        if re.search(r"[a-z\d]$", part[at:m.start()], re.IGNORECASE) and not part[at:m.start()].endswith(" "):
            continue   # "A4", "X1": a name with a digit
        if not at:
            topic = re.match(r"^(?P<name>.+?)(?:은|는)\s+(?P<attr>.+)$", lead)
            known = re.search(rf"(?:^|\s)(?P<attr>{'|'.join(x.words for x in ATTRIBUTES.values())})\s*{_TIES}?$", lead, re.IGNORECASE)
            if topic:
                option, attr = topic.group("name"), topic.group("attr")
            elif known:
                option, attr = lead[:known.start()], known.group("attr")
            else:
                option, attr = re.sub(r"(?<=[가-힣a-zA-Z\d])(?:은|는)$", "", lead), ""
        else:
            attr = lead
        attr = re.sub(rf"(?<=[가-힣]){_TIES}$|^(?:is|has|a|the)\s+", "", _tidy(attr))
        try:
            x = arith.amount(m.group("n"))
        except arith.ParseError:
            return "", []
        unit = (m.group("unit") or m.group("cash") or "").lower()
        out.append((attr, int(x) if float(x).is_integer() else x, {"₩": "원"}.get(unit, unit)))
        at = m.end()
    return _tidy(option), out


def read(text: str) -> Optional[Table]:
    """The table a message begins, or None: it names two options or more, with two attributes or more between them."""
    said = text.strip()
    if len(said) > 2000 or not re.search(r"\d", said):
        return None
    m = _HEAD.match(said)
    ask = _ASKS.search(said)
    if not m and not ask:
        return None
    body = _ASKS.sub("", m.group("body") if m else said)
    ko = bool(re.search(r"[가-힣]", text))
    rows: List[Tuple[str, List[Tuple[str, Any, str]]]] = []
    for part in _SPLIT.split(body):
        if not part or not part.strip():
            continue
        option, got = cells(part)
        if not got:
            return None
        if option:
            rows.append((option, got))
        elif rows:
            rows[-1] = (rows[-1][0], [*rows[-1][1], *got])
        else:
            return None
    if len(rows) < 2 or len({o.lower() for o, _ in rows}) != len(rows) or len(rows) > 20 or any(not re.search(r"[^\W\d_]", o) or len(o) > 24 for o, _ in rows):
        return None
    return table(rows, ko)


def column(attr: str, unit: str, ko: bool) -> str:
    """What the column of a value is called."""
    kind = kind_of(attr, unit)
    if not attr or attr.lower() in ("월", "월 요금") or not ko and kind:
        return ("월 요금" if attr.startswith("월") else ATTRIBUTES[kind].ko if ko else ATTRIBUTES[kind].en if attr.lower() not in ("cost", "costs") else "cost") if kind else ""
    return attr


def into(x: Any, unit: str, to: str) -> Any:
    """`x` of `unit` in `to`; None when one cannot be had from the other."""
    if unit == to or not unit or not to:
        return x
    for a in ATTRIBUTES.values():
        if unit in a.units and to in a.units:
            if a.units is ATTRIBUTES["price"].units and a.units[unit] != a.units[to]:
                return None   # an exchange rate is never made up
            v = round(x * a.units[unit] / a.units[to], 6)
            return int(v) if float(v).is_integer() else v
    return None


def table(rows: Sequence[Tuple[str, List[Tuple[str, Any, str]]]], ko: bool) -> Optional[Table]:
    names: List[str] = []
    units: List[str] = []
    held: List[Dict[str, Any]] = []
    for _, got in rows:
        row: Dict[str, Any] = {}
        for attr, x, unit in got:
            name = column(attr, unit, ko)
            if not name or name in row or "," in name or len(name) > 20:
                return None
            if name not in names:
                names.append(name)
                units.append(unit)
            k = names.index(name)
            units[k] = units[k] or unit
            x = into(x, unit, units[k])
            if x is None:
                return None
            row[name] = x
        held.append(row)
    if len(names) < 2 or len(names) > 12:
        return None
    return Table([o.replace("{", "").replace("}", "").replace(",", " ") for o, _ in rows], [x.replace("{", "").replace("}", "") for x in names], [[r.get(k) for k in names] for r in held], units)


# --- what is computed ----------------------------------------------------------------------------------------------------------
def best(rows: Sequence[Sequence[Any]], less: bool) -> List[str]:
    """The names of [[name, value], ...] with the least, or the most."""
    top = (min if less else max)(v for _, v in rows)
    return [name for name, v in rows if v == top]


def _wins(val: Any, lang: str) -> str:
    rows, less = val
    names = best(rows, less)
    return ", ".join(names) if len(names) < len(rows) else ("모두 같음" if lang == "ko" else "all the same")


EXTRA.update({"wins": _wins})


def build(b: "Build") -> None:
    """For each attribute with a better side, which option is best by it; no option is called the best of all."""
    names = dict(b.items)
    text: Dict[str, List[str]] = {"en": [], "ko": []}
    args: Dict[str, Any] = {}
    for (j, of), unit in zip(b.criteria, b.units):
        a = ATTRIBUTES.get(kind_of(of, unit))
        ids = [x for x in b.values["v"] if x.endswith(f"x{j}")]
        if a is None or a.less is None or len(ids) < 2:
            continue
        rows = [[names[int(re.search(r"\.v(\d+)x", x).group(1))], {"ref": x}] for x in ids]  # type: ignore[union-attr]
        done = b.make(f"best{j}", {"en": f"best {of}", "ko": f"{i18n.josa(of, '이/가')} 나은 쪽"}, ids, {"wins": [rows, a.less]}, FINDING)
        args[f"b{j}"] = {"ref": done}
        text["ko"].append(f"{i18n.josa(of, '은/는')} {{b{j}}}")
        text["en"].append(f"{of}: {{b{j}}}")
    if args:
        b.make("summary", {"en": "better by", "ko": "항목별로 나은 쪽"}, [v["ref"] for v in args.values()], {"format": {k: ", ".join(v) for k, v in text.items()}, "args": args}, DECISION)
    else:
        b.make("summary", {"en": "options", "ko": "선택지"}, b.values["v"], {"format": {k: ", ".join(names.values()) for k in text}, "args": {}}, DECISION)


__all__ = ["ATTRIBUTES", "Attribute", "Table", "best", "build", "cells", "column", "into", "kind_of", "read"]
