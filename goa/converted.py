"""Values said without the name a spec gives them: "180cm 75kg", "3만원에 사서", "하루 6시간 주 5일", "2020-03-01 입사".

An input of a spec may list `units` only it is counted in ("cm", "쪽"), `phrases` that point at it, with `#` where its number
stands (`₩` when only an amount of money is meant) and `_` for a number that is not its own ("#에 사서", "_m x #m"), and `ways` it can be worked out from what is said
instead. Every conversion there is is a row of WAYS, so a spec only names them. `read` runs before anything else binds a
number, on a message that names the work, and gives each number to one input at most; what was converted is said."""
from __future__ import annotations

import datetime
import math
import re
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import days, i18n, log
from .patterns import lazy

if TYPE_CHECKING:
    from .specskill import SpecSkill

_log = log.get("converted")

_FIRST = 0xE000                    # a number stands as one private-use character in what the patterns read
_MARK = "[\ue000-\uf8ff]"
_WON = r"(?:\s?(?:원|won\b|krw\b|달러|불(?![가-힣])|유로|엔|위안|파운드|dollars?\b|euros?\b|yen\b))?"
_GAP = r"(?:에서|에|으로|을|를|은|는|이|가|씩|로|도|의|간|동안|이고|하고)?[\s,]{0,4}"
YEAR, MONTH = 365, 365 / 12


class Got(NamedTuple):
    values: Dict[str, Any]                 # input id -> its value
    spans: List[Tuple[int, int]]           # what of the message they were read from
    notes: List[Tuple[str, str]]           # (Korean, English) for each conversion
    refused: List[Tuple[str, str, str, Any]]   # (input id, its words, why, the limit)


class _Way(NamedTuple):
    pattern: str                           # as a phrase; every `#` is a number it uses
    work: Callable[..., Any]               # its numbers -> the value, or None
    ko: str
    en: str
    keeps: bool = False                    # the numbers are read for another input too
    also: str = ""                         # the end of the id of an input that is its last number, where the spec has one
    needs: str = ""                        # the end of the id of an input whose value it takes first


@lru_cache(maxsize=1024)
def _phrase(text: str, far: bool = False) -> Any:
    """`text` of a spec as a pattern over the marked message: `#` and `_` are numbers, a space is any short particle or gap
    (`far`: over a comma too), and only `(a|b)`, `(…)?` keep their meaning."""
    put = {"#": f"({_MARK}){_WON}\\s?", "₩": f"({_MARK}){_WON}\\s?", "_": f"(?:{_MARK}){_WON}\\s?", " ": _GAP if far else _GAP.replace("[\\s,]", r"\s"), "(": "(?:", "|": "|", ")": ")", "?": "?"}
    body = "".join(put.get(c) or re.escape(c) for c in text.lower())
    lead = r"(?<![a-z])" if re.match(r"[a-z]", text.lower()) else ""
    tail = r"(?![a-z])" if re.search(r"[a-z]$", text.lower()) else ""
    return lazy(lead + body + tail)   # opening a conversation reads every spec, and few of their phrases are asked for


def _is_money(n: Any, t: str) -> bool:
    """Whether a number can only be money: it says so, or is counted in 만 and nothing else."""
    return bool(n.currency or type(n.value) is int and n.value >= 10 ** 6 and not re.match(r"\s?[%a-z]", t[n.end:]) or re.match(r"\s?(?:원|won\b|krw\b)", t[n.end:]) or re.search(r"^₩|[천만억]$", t[n.start:n.end])
                and not re.match(r"\s?(?:%|[가-힣]?(?:개|명|건|시간|년|일)(?![가-힣]))", t[n.end:]))


def check_phrase(text: str) -> str:
    """Why `text` is no phrase a spec can have, or ""."""
    if text.count("#") + text.count("₩") != 1:
        return "a phrase needs one #"
    if len(text) > 60 or re.search(r"[\[\]{}*+^$\\.]", text):
        return "a phrase is at most 60 characters of words, (a|b) and (a)?"
    try:
        re.compile(re.sub(r"[^()|?]+", "x", text).replace("(", "(?:"))   # the rest is escaped: only these can be wrong
    except re.error as e:
        return f"cannot read it: {e}"
    return ""


def _area(a: Any, b: Any) -> Any:
    return round(a * b, 6)


WAYS: Dict[str, List[_Way]] = {
    # two sides -> square metres
    "area": [_Way("(가로|폭|너비) #(m|미터) (세로|높이|길이) #(m|미터)", _area, "{0}m × {1}m로 넓이를 {v}㎡로 계산했습니다.", "{0} m × {1} m is an area of {v} m²."),
             _Way("#(m|미터|meters|metres)? (x|×|by|곱하기) #(m|미터|meters|metres)", _area, "{0}m × {1}m로 넓이를 {v}㎡로 계산했습니다.", "{0} m × {1} m is an area of {v} m².")],
    "square": [_Way("#cm (x|×) #cm", lambda a, b: round(a * b / 10000, 6), "{0}cm × {1}cm 한 장은 {v}㎡입니다.", "One of {0} × {1} cm is {v} m²."),
               _Way("#cm ((정사각|정방형|짜리|각))? (타일|tile|tiles)", lambda a: round(a * a / 10000, 6), "한 변 {0}cm 타일 한 장은 {v}㎡로 보았습니다.", "I took a {0} cm tile as a square of {v} m².")],
    # so much a day, for so many days
    "by_day": [_Way("(하루|매일|일일)( 평균)? #(시간|kwh|개|쪽) #일", lambda a, b: round(a * b, 6), "하루 {0}씩 {1}일로 모두 {v}입니다.", "{0} a day for {1} days makes {v}.", also="days"),
               _Way("#(hours|hour|kwh) (a|per|each) day (for )?#days", lambda a, b: round(a * b, 6), "하루 {0}씩 {1}일로 모두 {v}입니다.", "{0} a day for {1} days makes {v}.", also="days")],
    "by_week": [_Way("(하루|매일) #시간 (주|일주일에|매주) #일", lambda a, b: round(a * b, 6) if b <= 7 else None, "하루 {0}시간씩 주 {1}일로 한 주에 {v}시간입니다.", "{0} hours a day, {1} days a week make {v} hours a week."),
                _Way("(주|일주일에|매주) #일 (하루|매일)? #시간", lambda b, a: round(a * b, 6) if b <= 7 else None, "주 {0}일, 하루 {1}시간으로 한 주에 {v}시간입니다.", "{0} days a week, {1} hours a day make {v} hours a week."),
                _Way("#hours (a|per) day #days (a|per) week", lambda a, b: round(a * b, 6) if b <= 7 else None, "하루 {0}시간씩 주 {1}일로 한 주에 {v}시간입니다.", "{0} hours a day, {1} days a week make {v} hours a week.")],
    # how long a customer stays -> how many leave a month
    "stay": [_Way("(평균 )?#(개월|달) (유지|사용|구독|이용|머)", lambda n: round(100 / n, 4) if n >= 1 else None, "평균 {0}개월 유지는 월 이탈률 {v}%로 바꿔 계산했습니다.", "Staying {0} months on average is a churn of {v}% a month."),
             _Way("(stay|stays|for|keep|retention of) (about |an average of )?#months", lambda n: round(100 / n, 4) if n >= 1 else None, "평균 {0}개월 유지는 월 이탈률 {v}%로 바꿔 계산했습니다.", "Staying {0} months on average is a churn of {v}% a month.")],
    # what is left after 3.3% -> what is paid
    "net_of_tax": [_Way("(세후|실수령|실수령액|손에) #", lambda n: math.ceil(n / 0.967), "세후 {0}원이 되려면 3.3%를 떼기 전 지급액은 {v}원입니다.", "To be left with {0} won after 3.3%, the pay before it is {v} won."),
                   _Way("(after tax|take home|net of tax) (of )?#", lambda n: math.ceil(n / 0.967), "세후 {0}원이 되려면 3.3%를 떼기 전 지급액은 {v}원입니다.", "To be left with {0} won after 3.3%, the pay before it is {v} won."),
                   _Way("# (after tax|take home|net of tax)", lambda n: math.ceil(n / 0.967), "세후 {0}원이 되려면 3.3%를 떼기 전 지급액은 {v}원입니다.", "To be left with {0} won after 3.3%, the pay before it is {v} won.")],
    "lowered": [_Way("#(에서)? #(으로|로) (낮추|줄이|내리|낮춰|줄여|내려)", lambda a, b: a - b if a > b else None, "보증금에서 줄어드는 {v}원을 월세로 바꿔 계산했습니다.", "I worked it out for the {v} won the deposit goes down by."),
                _Way("from # to #", lambda a, b: a - b if a > b else None, "보증금에서 줄어드는 {v}원을 월세로 바꿔 계산했습니다.", "I worked it out for the {v} won the deposit goes down by.")],
    "outage": [_Way("#분 (장애|중단|다운|멈)", lambda n, d: round(100 - n * 100 / (d * 1440), 4) if n < d * 1440 else None, "{0}분 중단은 가동률 {v}%입니다.", "{0} minutes down is an uptime of {v}%.", needs="days"),
               _Way("#시간 (장애|중단|다운|멈)", lambda n, d: round(100 - n * 6000 / (d * 1440), 4) if n * 60 < d * 1440 else None, "{0}시간 중단은 가동률 {v}%입니다.", "{0} hours down is an uptime of {v}%.", needs="days"),
               _Way("#minutes (of )?(down|downtime|outage)", lambda n, d: round(100 - n * 100 / (d * 1440), 4) if n < d * 1440 else None, "{0}분 중단은 가동률 {v}%입니다.", "{0} minutes down is an uptime of {v}%.", needs="days")],
    # so many in so many days -> how many a day
    "deadline": [_Way("#(쪽|페이지) #일 (안에|만에|동안|내에)", lambda a, b: math.ceil(a / b) if b else None, "{1}일 안에 마치려면 하루 {v}쪽입니다.", "Done in {1} days, that is {v} a day.", keeps=True),
                 _Way("#(쪽|페이지) #주 (안에|만에|동안|내에)", lambda a, b: math.ceil(a / b / 7) if b else None, "{1}주 안에 마치려면 하루 {v}쪽입니다.", "Done in {1} weeks, that is {v} a day.", keeps=True),
                 _Way("#pages in #days", lambda a, b: math.ceil(a / b) if b else None, "{1}일 안에 마치려면 하루 {v}쪽입니다.", "Done in {1} days, that is {v} a day.", keeps=True),
                 _Way("#pages in #weeks", lambda a, b: math.ceil(a / b / 7) if b else None, "{1}주 안에 마치려면 하루 {v}쪽입니다.", "Done in {1} weeks, that is {v} a day.", keeps=True)],
    "economy": [_Way("연비 (리터당 )?#(km|킬로)?", lambda n, d: round(d / n, 4) if n else None, "연비 {0}km로 필요한 연료를 {v}L로 계산했습니다.", "At {0} km a liter that takes {v} L.", needs="distance"),
                _Way("리터당 #(km|킬로)", lambda n, d: round(d / n, 4) if n else None, "연비 {0}km로 필요한 연료를 {v}L로 계산했습니다.", "At {0} km a liter that takes {v} L.", needs="distance"),
                _Way("#km (per|a) (liter|litre)", lambda n, d: round(d / n, 4) if n else None, "연비 {0}km로 필요한 연료를 {v}L로 계산했습니다.", "At {0} km a liter that takes {v} L.", needs="distance")],
    "service": [],                          # two dates: see `_service`
    "heads": [],                            # several groups of people: see `_heads`
}

_DAY = r"(\d{4}-\d{2}-\d{2})"
_SERVED = lazy(_DAY + r"[^\d]{0,12}?(?:입사|부터|시작|~|에서|joined|to|until)[^\d]{0,16}?" + _DAY + r"|(?:joined|started|from)[^\d]{0,8}" + _DAY + r"[^\d]{0,24}?" + _DAY)
_HEADS = r"\s?(?:명|people\b|adults?\b|children\b|kids\b)"
_NOUN = r"[^\W\d_\ue000-\uf8ff]{1,12}"


def service_years(first: datetime.date, last: datetime.date) -> float:
    """Years from `first` to `last`, the last day worked included: whole years, and the days over as a part of a year."""
    end = last + datetime.timedelta(1)
    whole = end.year - first.year - ((end.month, end.day) < (first.month, first.day))
    since = days.add_months(first, 12 * whole)
    return round(whole + (end - since).days / YEAR, 4)


def _service(t: str) -> Optional[Tuple[float, int, int, Tuple[str, str]]]:
    from . import lists   # only a message with two dates needs it
    if len(re.findall(r"\d{4}", t)) < 2:
        return None
    text = lists.dates(t)
    m = _SERVED.search(text)
    if not m:
        return None
    first, last = (datetime.date.fromisoformat(x) for x in (m.group(1) or m.group(3), m.group(2) or m.group(4)))
    if not first < last:
        return None
    years = service_years(first, last)
    shown = i18n.number(round(years, 2))
    spots = [x.span() for x in re.finditer(r"\d{4}\s?[-./년]\s?\d{1,2}\s?[-./월]\s?\d{1,2}(?:\s?일)?|[a-z]{3,9}\.? \d{1,2}(?:st|nd|rd|th)?,? \d{4}", t)][:2]
    if len(spots) < 2:
        return None
    return years, spots[0][0], spots[1][1], (f"{first}부터 {last}까지 근속 {shown}년으로 계산했습니다.", f"From {first} to {last} is {shown} years of service.")


_KINDS = (("length", r"km|cm|mm|m|킬로미터|센티미터|센티|센치|미터|miles?|마일|inch(?:es)?|feet|ft"), ("weight", r"kg|mg|g|t|킬로그램|그램|톤|lbs?|pounds?"),
          ("volume", r"ml|l|리터|liters?|litres?|갤런|gallons?"), ("energy", r"kwh|wh|킬로와트시?"), ("area", r"㎡|m2|m²|평|제곱미터"),
          ("time", r"개월|달|년|주일?|일|시간|분|초|years?|months?|weeks?|days?|hours?|minutes?"), ("pages", r"쪽|페이지|pages?"),
          ("people", r"명|인|사람|people|persons?|guests?|employees"), ("points", r"점|points?"),
          ("count", r"개|대|장|권|병|잔|벌|켤레|자루|건|회|번|편|마리|세트|박스|통|units?|pcs|pieces?|items?|servers?|shares?"))
_KIND = [(kind, lazy(rf"\s?(?:{pat})(?![a-z²])(?![가-힣]{{3}})")) for kind, pat in _KINDS]


def kind_of(after: str) -> str:
    """What a number followed by `after` counts: "length", "time", "people", "count", or "" when nothing says it."""
    best = max(((m.end(), kind) for kind, pat in _KIND for m in [pat.match(after)] if m), default=(0, ""))
    return best[1]


def kinds_of(item: Dict[str, Any]) -> frozenset:
    """What the numbers of an input can count, by the units its spec names and those in its label ("거리(km)")."""
    lab = item.get("label", "")
    words = [*item.get("units", ()), *item.get("convert", ()), *item.get("counts", ()), *item.get("keywords", ())]
    words += re.findall(r"\(([^)]*)\)", " ".join(lab.values()) if isinstance(lab, dict) else str(lab))
    return frozenset(filter(None, (kind_of(w.lower()) if any(pat.fullmatch(w.lower()) for _, pat in _KIND) else "" for w in words)))


def _shown(v: Any) -> str:
    return i18n.number(round(v, 4) if isinstance(v, float) else v)


def read(skill: "SpecSkill", t: str, tokens: List[Any]) -> Got:
    """What `t` (lowercased) says of the inputs of `skill` by a unit, a phrase, or something they can be worked out from.
    `tokens` are its numbers (specskill._Num)."""
    got = Got({}, [], [], [])
    if not tokens or len(t) > 2000 or len(tokens) > 200:
        return got
    _compound(skill, t, tokens, got)
    aided = [i for i in skill.inputs if i.get("units") or i.get("phrases") or i.get("ways")]
    if not aided:
        return got
    metres = any({"area", "square"} & set(i.get("ways", ())) or "m" in i.get("counts", ()) for i in aided)
    nums = []
    once = [tokens[0]._replace(start=m.start(1), end=m.end(1), value=1, currency="") for m in re.finditer(r"\bfor (an?|one) (?:year|month|week|day)\b", t)
            if not any(n.start < m.end(1) and m.start(1) < n.end for n in tokens)]   # "paid 600000 for a year"
    for n in sorted([*tokens, *once], key=lambda x: x.start):
        said = t[n.start:n.end]
        if said in ("한", "하나", "1") and _EACH.match(t, n.end):   # "한 대에 월 7만원" counts nothing
            got.spans.append((n.start, n.end))
            continue
        ratio = re.fullmatch(r"(\d[\d,]*)\s?/\s?(\d[\d,]*)", said)
        if ratio:   # "80/2000": two numbers, one of the other
            cut = n.start + ratio.end(1)
            nums += [n._replace(end=cut, value=int(ratio.group(1).replace(",", ""))), n._replace(start=n.start + ratio.start(2), value=int(ratio.group(2).replace(",", "")))]
        elif metres and n.value is not None and re.search(r"\d\s?m$", said):
            nums.append(n._replace(end=n.start + len(said[:-1].rstrip()), value=_whole(n.value / 10 ** 6)))
        elif n.value is not None:
            nums.append(n)
    marked, at, last = [], [], 0      # the message with a mark for each number, and where each character of it was
    for k, n in enumerate(nums):
        marked += [t[last:n.start], chr(_FIRST + k)]
        at += [*range(last, n.start), n.start]
        last = n.end
    marked.append(t[last:])
    at += [*range(last, len(t)), len(t)]
    m_text = "".join(marked)
    used = {k for k, n in enumerate(nums) for a, b in got.spans if a <= n.start < b}

    def span(m: "re.Match[str]") -> Tuple[int, int]:
        tail = m_text[m.end() - 1]
        return at[m.start()], nums[ord(tail) - _FIRST].end if ord(tail) >= _FIRST and ord(tail) < _FIRST + len(nums) else at[m.end() - 1] + 1

    if any("service" in i.get("ways", ()) for i in aided):
        served = _service(t)
        if served:
            item = next(i for i in aided if "service" in i["ways"])
            got.values[item["id"]] = served[0]
            got.spans.append((served[1], served[2]))
            got.notes.append(served[3])
            used |= {k for k, n in enumerate(nums) if served[1] <= n.start < served[2]}
    late: List[Tuple[Dict[str, Any], _Way, List[Any]]] = []
    for item in aided:
        for way in (w for name in item.get("ways", ()) for w in WAYS[name]):
            if item["id"] in got.values:
                break
            m = _phrase(way.pattern, True).search(m_text)
            ks = [ord(x) - _FIRST for x in m.groups() if x] if m else []
            if not m or used & set(ks):
                continue
            values = [nums[k].value for k in ks]
            if way.needs:
                late.append((item, way, values))
            else:
                v = way.work(*values)
                if v is None:
                    continue
                got.values[item["id"]] = _whole(v)
                got.notes.append(_noted(way, values, v))
                more = next((i["id"] for i in aided + list(skill.inputs) if way.also and i["id"].endswith("." + way.also)), "")
                if more:
                    got.values[more] = values[-1]
            used |= set(ks[1:] if way.keeps else ks)
            got.spans.append((nums[ks[1]].start, nums[ks[1]].end) if way.keeps else span(m))
    # a phrase may point at a number, or a unit count it, for one input only
    claims: Dict[int, List[Tuple[str, Optional[Tuple[int, int]]]]] = {}
    for item in aided:
        for phrase in item.get("phrases", ()):
            m = next((m for m in _phrase(phrase).finditer(m_text) if ord(m.group(1)) - _FIRST not in used
                      and ("₩" not in phrase or _is_money(nums[ord(m.group(1)) - _FIRST], t))), None)
            if m and item["id"] not in got.values:
                claims.setdefault(ord(m.group(1)) - _FIRST, []).append((item["id"], None if "_" in phrase else span(m)))
                break
    for k, wants in claims.items():
        if len({cid for cid, _ in wants}) == 1 and wants[0][0] not in got.values:
            if _take(skill, got, wants[0][0], nums[k], t) and wants[0][1]:
                got.spans.append(wants[0][1])   # its words too: "서버비 월 500만원" says nothing of another work
            used.add(k)
    for item in aided:
        units = sorted(item.get("units", ()), key=len, reverse=True)
        if not units or item["id"] in got.values:
            continue
        unit = re.compile(r"\s?(?:" + "|".join(re.escape(u.lower()) + (r"(?![a-z])" if u[-1].isascii() else "") for u in units) + ")")
        hits = [k for k, n in enumerate(nums) if k not in used and unit.match(t, n.end) and not n.currency and not _other_name(skill, item["id"], t, n.start)
                and not re.match(r"\s?\S{1,8}?(?:이|을|를)?\s?(?:말고|아니라|아니고|아니면|또는)|\s?\S{0,4}?\s?(?:더|덜|늘|줄|추가)", t[n.end:])]
        if "heads" in item.get("ways", ()) and len(hits) > 1:
            who = [re.search(rf"({_NOUN})\s*(?:은|는|이|가|:)?\s*$", t[max(0, nums[k].start - 16):nums[k].start]) for k in hits]
            names = [w.group(1) for w in who if w]
            own = {w for _, words in skill._num_keywords for w in words}
            if len(set(names)) == len(hits) and not own & set(names):   # "수강생 25명 ... 행사 60명" is not a count in two parts
                whole = sum(nums[k].value for k in hits)
                got.values[item["id"]] = whole
                rows = ", ".join(f"{name} {_shown(nums[k].value)}{'명' if skill.lang == 'ko' else ''}" for name, k in zip(names, hits))
                got.notes.append((f"{rows}을 더해 {skill.label(item['id'])} {_shown(whole)}명으로 계산했습니다.",
                                  f"I added {rows} up to {_shown(whole)} ({skill.label(item['id'])})."))
                used |= set(hits)
                got.spans.extend([(w.start(1) + max(0, nums[k].start - 16), unit.match(t, nums[k].end).end()) for w, k in zip(who, hits) if w])  # type: ignore[union-attr]
                continue
        if len(hits) == 1:
            _take(skill, got, item["id"], nums[hits[0]], t, unit.match(t, nums[hits[0]].end).end())  # type: ignore[union-attr]
            used.add(hits[0])
    for item, way, values in late:
        need = next((i["id"] for i in skill.inputs if i["id"].endswith("." + way.needs)), "")
        base = got.values.get(need, skill._items[need].get("default") if way.needs == "days" else None)
        v = way.work(*values, base) if base else None
        got.values[item["id"]] = _whole(v) if v is not None else None   # None: said, and still to be asked about
        if v is not None:
            got.notes.append(_noted(way, values, v))
    if got.values:
        _log.info("spec %s: read by unit, phrase or conversion: %s", skill.name, got.values)
    return got


_EACH = re.compile(r"\s?(?:대|개|명|건|권|장|병|시간|사람|곳|달|주)(?:에|당|마다)(?![가-힣])")
_YEARS_MONTHS = re.compile(r"\s?(?:년|years?)(?:\s?(?:and|,))?\s?$")


def _compound(skill: "SpecSkill", t: str, tokens: List[Any], got: Got) -> None:
    """"6년 3개월" for an input that takes both years and months."""
    for a, b in zip(tokens, tokens[1:]):
        if a.value is None or b.value is None or b.start - a.end > 12 or not _YEARS_MONTHS.fullmatch(t[a.end:b.start]):
            continue
        tail = re.match(r"\s?(?:개월|months?)", t[b.end:])
        if not tail:
            continue
        for cid, words in skill._num_keywords:
            if cid in got.values or not ({"년", "years"} & set(words) and {"개월", "months"} & set(words)):
                continue
            (x, odd), (y, off) = skill._in_unit(cid, a, t), skill._in_unit(cid, b, t)
            if not odd and not off:
                got.values[cid] = _whole(round(x.value + y.value, 6))
                got.spans.append((a.start, b.end + tail.end()))
                break


def _take(skill: "SpecSkill", got: Got, cid: str, n: Any, t: str, end: int = 0) -> bool:
    """The number `n` as the value of `cid`, in its unit; a unit or a currency it has no use for stays unread."""
    num, strange = skill._in_unit(cid, n, t)
    home = skill._home(cid)
    if num.currency and home and num.currency != home:
        got.refused.append((cid, t[n.start:n.end] + (re.match(r"\s?(?:달러|불|유로|엔|위안|파운드|dollars?|euros?|yen)?", t[n.end:]) or [""])[0], "currency", home))
        got.spans.append((n.start, n.end))
        return False
    if num.value is None or strange and not end:
        return False
    got.values[cid] = num.value
    end = end or n.end
    m = re.compile(r"\s?(?:원|won\b|krw\b)").match(t, end)
    got.spans.append((n.start, m.end() if m else end))
    return True


def _other_name(skill: "SpecSkill", cid: str, t: str, start: int) -> bool:
    """Whether the number at `start` stands right after the name of another input."""
    lead = re.sub(r"(?:은|는|이|가|을|를|:|\s)+$", "", t[max(0, start - 24):start])
    from .specskill import UNITS
    return any(other != cid and any(lead.endswith(w) for w in words if len(w) > 1 and w not in UNITS) for other, words in skill._num_keywords)


def _noted(way: _Way, values: List[Any], v: Any) -> Tuple[str, str]:
    said = [_shown(x) for x in values]
    return way.ko.format(*said, v=_shown(v)), way.en.format(*said, v=_shown(v))


def _whole(v: Any) -> Any:
    return int(v) if isinstance(v, float) and v.is_integer() else v


__all__ = ["WAYS", "Got", "check_phrase", "kind_of", "kinds_of", "read", "service_years"]
