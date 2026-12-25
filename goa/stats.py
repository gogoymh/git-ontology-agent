"""Powers, roots, lists of numbers, growth and days from today, asked for in one sentence and answered at once.

Like `calculator`, whose helpers it uses: every reader matches the whole sentence, nothing is stored, and what was
assumed is said (which standard deviation, how amounts without a unit were read, which day "today" is)."""
from __future__ import annotations

import calendar
import datetime
import math
import re
from collections import Counter
from fractions import Fraction
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from . import arith, i18n
from .calculator import _A, _DAYS_EN, _DAYS_KO, _HEAD_EN, _TAIL_KO, _W, Answer, NeedsFact, _amt, _full, _n, _re, _result, _won
from .calculator import answer as _answer

MAX_PERIODS = 1200     # how many times a growth may be applied
MAX_DAYS = 100000
_TOO_BIG = Answer("값이 너무 커서 계산하지 않았습니다. 더 작은 수로 알려 주세요.", "That comes to a number too large to work out. Please use smaller numbers.")
_NOT_REAL = Answer("음수의 제곱근이나 소수 제곱은 실수가 아니라서 값이 없습니다.", "A fractional power or square root of a negative number is no real number.")


# --- powers, roots, functions ----------------------------------------------------------------------------------------------
_NUM = rf"(?:-?\s?{_A}|\(\s?-?\s?{_A}\s?\))"


def _signed(text: str) -> Fraction:
    text = text.strip("() ")
    return -_amt(text.lstrip("- ")) if text.startswith("-") else _amt(text)


def _power(t: str) -> Optional[Answer]:
    m = _full(rf"({_NUM})\s*의\s*({_NUM})\s*(?:승|제곱){_TAIL_KO}", t) or _full(rf"{_HEAD_EN}({_NUM}) (?:raised )?to the (?:power (?:of )?)?({_NUM})(?:st|nd|rd|th)?(?: power)?", t)
    tree: Any = None
    if m:
        tree = {"power": [_signed(m.group(1)), _signed(m.group(2))]}
    if tree is None:
        m = _full(rf"({_NUM})\s*(?:의)?\s*(제곱|세제곱){_TAIL_KO}", t) or _full(rf"{_HEAD_EN}({_NUM}) (squared|cubed)", t)
        if m:
            tree = {"power": [_signed(m.group(1)), Fraction(3 if m.group(2) in ("세제곱", "cubed") else 2)]}
    if tree is None:
        m = _full(rf"(?:루트|√)\s*({_NUM}){_TAIL_KO}", t) or _full(rf"({_NUM})\s*의\s*(?:양의 )?(?:제곱근|루트){_TAIL_KO}", t) \
            or _full(rf"{_HEAD_EN}(?:the )?(?:square root|sqrt)(?: of)? ({_NUM})", t)
        if m:
            tree = {"sqrt": _signed(m.group(1))}
    try:
        if tree is None:  # "max(3, 5)는?", "2^10 = ?"
            said = _re(rf"^(?:{_HEAD_EN})").sub("", t)
            said = _re(_TAIL_KO + r"$").sub("", said).strip(" =:")
            if not (arith.CALL.search(said) or "^" in said or "**" in said) or "=" in said:
                return None
            tree = arith.parse(said)
        value = arith.exact(tree)
        if abs(value) > arith.MAX_POWER:
            return _TOO_BIG
    except arith.ParseError as e:
        return _TOO_BIG if e.reason == "big" else _NOT_REAL if e.reason == "root" else None
    if value.denominator != 1:  # a root is asked for its digits: "루트 2는?" is 1.414214
        said = f"{float(value):.7g}"
        return Answer(f"{said}입니다.", f"That is {said}.")
    return _result("", value)


# --- lists of numbers ------------------------------------------------------------------------------------------------------
_KINDS = (("mean", r"평균(?:값|치)?|average|mean"), ("median", r"중앙\s?값|중간\s?값|중위\s?(?:값|수)|median"), ("sum", r"합계|총합|총계|합|sum|total"),
          ("max", r"최[댓대]\s?값|최고(?:값|치|점)?|가장\s*(?:큰|높은)\s*(?:값|수|것|숫자|달|날)?|제일\s*(?:큰|높은)\s*(?:값|수|것|숫자|달|날)?|max(?:imum)?|largest|highest|biggest"),
          ("min", r"최[솟소]\s?값|최저(?:값|치|점)?|가장\s*(?:작은|낮은)\s*(?:값|수|것|숫자|달|날)?|제일\s*(?:작은|낮은)\s*(?:값|수|것|숫자|달|날)?|min(?:imum)?|smallest|lowest"),
          ("stdev", r"표준\s?편차|standard deviation|std ?dev"), ("variance", r"분산|variance"), ("range", r"범위|range"), ("mode", r"최빈\s?값|mode"),
          ("growth", r"(?:전?월별\s*|전?월\s*대비\s*|전년\s*대비\s*|분기별\s*)?(?:성장률|증가율|증감률|상승률)|growth(?: rates?)?"))
_KIND = "(?:" + "|".join(p for _, p in _KINDS) + ")"
_LABEL = (r"(?:\d{1,2}\s?월|\d\s?분기|(?:19|20)\d\d\s?년|\d{1,3}\s?(?:주차|일차|회차|차)|[월화수목금토일]요일"
          r"|(?:19|20)\d\d(?=\s*:)|q[1-4]|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*|(?:week|day|month|year) \d{1,3})")
_ITEM = rf"(?:(?:{_LABEL})(?:은|는|에|에는)?\s*[:=]?\s*)?[₩$]?-?{_A}\s?(?:원|won|krw|달러|dollars?|usd|점|명|개|건|kg|cm|시간|분|%)?"
_BETWEEN = r"(?:\s*[,/;]\s*(?:and\s+|그리고\s+)?|\s+and\s+|\s*(?:와|과|랑|이랑|하고)\s+|\s+)"
_LIST = rf"(?P<list>{_ITEM}(?:{_BETWEEN}{_ITEM}){{1,99}})"
_ASK_KINDS = rf"(?P<kinds>{_KIND}(?:\s*(?:,|와|과|랑|이랑|하고|및|그리고|and)\s*{_KIND}){{0,5}})"
_LISTS = (
    rf"(?:(?P<what>[가-힣][가-힣 ]{{0,14}}?)(?:이|가|은|는)?\s+)?{_LIST}\s*(?:이야|야|이에요|예요|입니다|이고|인데|일 ?때|이면|다)?\s*[.,:]?\s*(?:이 ?중(?:에서?)?|중(?:에서?)?|에서|의)?\s*(?:(?!{_KIND})[가-힣]{{1,8}}(?:의)?\s+)?{_ASK_KINDS}{_TAIL_KO}(?:\s*각각[가-힣 ]*)?",
    rf"{_ASK_KINDS}(?:을|를)?\s*(?:계산해|구해|알려)\s*(?:줘|주세요)\s*[:.,]?\s*{_LIST}",
    rf"{_HEAD_EN}(?:the )?{_ASK_KINDS}(?: value| number)? (?:of|in|among|for|from)(?: these(?: numbers)?:?)? {_LIST}",
    rf"(?P<what>[a-z][a-z ]{{0,24}}?) (?:is|are|was|were) {_LIST}[.,;]?\s*{_HEAD_EN}(?:the )?{_ASK_KINDS}(?: value)?",
)


class _Row(NamedTuple):
    label: str
    value: Fraction


def _rows(said: str) -> Tuple[List[_Row], str]:
    """The numbers of a list with what each was called, and what to say when a unit was carried over to all of them."""
    out: List[Tuple[str, str]] = []
    for m in re.finditer(rf"(?:(?P<label>{_LABEL})(?:은|는|에|에는)?\s*[:=]?\s*)?[₩$]?(?P<sign>-?)(?P<n>{_A})", _commas(said)):
        out.append((m.group("label") or "", m.group("sign") + m.group("n")))
    scale = _re(r"(천만|백만|십만|만|천|억)$").search(out[-1][1])
    bare = [re.fullmatch(r"-?[\d,.]+", n) for _, n in out[:-1]]
    if scale and bare and all(bare):  # "3000, 3500, 5000만원": the last unit counts for every one
        last = _signed(out[-1][1][:scale.start()])
        first = [_signed(n) for _, n in out[:-1]]
        if last and all(Fraction(1, 100) <= abs(x / last) <= 100 for x in first):
            return [_Row(label, _signed(n if i == len(out) - 1 else n + scale.group(1))) for i, (label, n) in enumerate(out)], scale.group(1)
    return [_Row(label, _signed(n)) for label, n in out], ""


def _commas(said: str) -> str:
    """`said` with the commas that separate two numbers written apart from those inside one ("1,200")."""
    said = _re(r"(?<=\d),(?=\s|\d{1,2}(?!\d)|\d{4})").sub(" ; ", said)
    # "100,200,300" could be one number or three: three when the message has no other separator
    return said if ";" in said or not _re(r"^\s*\d{1,3}(?:,\d{3})+\s*$").match(said) else said.replace(",", " ; ")


def _lists(t: str) -> Optional[Answer]:
    if not _re(_KIND).search(t):
        return None
    m = next((m for m in (_full(p, t) for p in _LISTS) if m), None)
    if m is None:
        return None
    rows, carried = _rows(m.group("list"))
    xs = [r.value for r in rows]
    if len(xs) < 2:
        return None
    kinds = [k for x in _re(_KIND).finditer(m.group("kinds")) for k, p in _KINDS if _full(p, x.group())]
    ko, en = _won(m.group("list"))
    if "%" in m.group("list"):
        ko = en = "%"
    amount = (lambda x: _n(x) + ko, lambda x: _n(x) + en)
    out_ko, out_en = [], []
    for kind in dict.fromkeys(kinds):
        a, b = _one(kind, rows, amount)
        out_ko.append(a)
        out_en.append(b)
    if carried:
        out_ko.append(f"숫자 {len(xs)}개를 모두 ‘{carried}’ 단위로 읽었습니다.")
        out_en.append(f"I read all {len(xs)} numbers in units of {_n(arith.SCALE[carried])}.")
    return Answer(" ".join(out_ko), " ".join(out_en))


def _one(kind: str, rows: List[_Row], amount: Tuple[Callable[[Fraction], str], Callable[[Fraction], str]]) -> Tuple[str, str]:
    ko, en = amount
    xs = [r.value for r in rows]
    n = len(xs)
    mean = sum(xs, Fraction(0)) / n
    if kind == "growth":
        return _growth(rows)
    if kind in ("variance", "stdev"):
        squares = sum(((x - mean) ** 2 for x in xs), Fraction(0))
        both = [squares / n, squares / (n - 1)]
        if kind == "stdev":
            both = [arith.exact({"sqrt": x}) for x in both]
        word, name = ("표준편차는", "standard deviation") if kind == "stdev" else ("분산은", "variance")
        return (f"{word} {_n(both[0])}입니다(모집단 기준). 표본 기준으로는 {_n(both[1])}입니다.",
                f"The {name} is {_n(both[0])} for a whole population, {_n(both[1])} for a sample.")
    if kind == "mode":
        count = Counter(xs)
        top = max(count.values())
        if top == 1:
            return "두 번 이상 나온 값이 없어 최빈값이 없습니다.", "No value appears more than once, so there is no mode."
        modes = [x for x in count if count[x] == top]
        return f"최빈값은 {', '.join(map(ko, modes))}입니다({top}번).", f"The mode is {', '.join(map(en, modes))} ({top} times)."
    if kind in ("max", "min"):
        row = (max if kind == "max" else min)(rows, key=lambda r: r.value)
        where = f"({row.label})" if row.label else ""
        return (f"{'최댓값은' if kind == 'max' else '최솟값은'} {ko(row.value)}{where}입니다.",
                f"The {'largest' if kind == 'max' else 'smallest'} is {en(row.value)}{' ' + where if where else ''}.")
    if kind == "median":
        s = sorted(xs)
        value, word, name = (s[(n - 1) // 2] + s[n // 2]) / 2, "중앙값은", "median"
    elif kind == "range":
        value, word, name = max(xs) - min(xs), "최댓값과 최솟값의 차이는", "range"
    elif kind == "sum":
        value, word, name = sum(xs, Fraction(0)), "합계는", "sum"
    else:
        value, word, name = mean, "평균은", "average"
    return f"{word} {ko(value)}입니다.", f"The {name} is {en(value)}."


def _growth(rows: List[_Row]) -> Tuple[str, str]:
    if any(r.value == 0 for r in rows[:-1]):
        raise NeedsFact("0에서 시작한 성장률은 구할 수 없습니다. 0이 아닌 값부터 알려 주세요.", "Growth from zero has no value. Start from a number other than zero.")

    def rate(a: Fraction, b: Fraction) -> str:
        return f"{_n(Fraction(round((b - a) / abs(a) * 10000), 100))}%"

    steps = list(zip(rows, rows[1:]))
    name = lambda i, ko: rows[i].label or f"{_n(rows[i - 1].value)} → {_n(rows[i].value)}"  # noqa: E731
    said_ko = ", ".join(f"{name(i + 1, True)} {rate(a.value, b.value)}" for i, (a, b) in enumerate(steps))
    said_en = ", ".join(f"{name(i + 1, False)} {rate(a.value, b.value)}" for i, (a, b) in enumerate(steps))
    whole = rate(rows[0].value, rows[-1].value)
    if len(steps) == 1:
        return f"성장률은 {whole}입니다.", f"The growth is {whole}."
    return (f"앞 값 대비 성장률은 {said_ko}입니다. 처음부터 끝까지는 {whole}입니다.", f"Growth over the one before: {said_en}. From first to last: {whole}.")


# --- growth over time, wages -----------------------------------------------------------------------------------------------
_EVERY_KO = {"달": "개월", "월": "개월", "해": "년", "년": "년", "주": "주", "일": "일", "날": "일", "분기": "분기"}


def _compound(t: str) -> Optional[Answer]:
    m = _full(rf"(?:[가-힣 ]{{0,14}}?\s)??({_A}){_W}(?:이|가|을|를|은|는)?\s*(?:매\s?(달|월|년|해|주|일|분기)|(연|월)(?:간|이율|리)?)\s*({_A})\s?(?:%|퍼센트|프로)(?:씩|의|로)?\s*"
              rf"(복리로|늘어나|늘|오르|증가하|성장하|커지|줄어들|줄|감소하|떨어지|내리)(?:면|다면|고|서|는데)?,?\s*(?:굴리면|예금하면|맡기면|투자하면)?\s*"
              rf"({_A})\s?(개월|달|년|주|일|분기)\s*(?:뒤|후|동안|지나면|이면)?(?:에|에는|엔|의)?\s*(?:굴리면|예금하면|맡기면|투자하면|지나면)?\s*(?:[가-힣]{{1,8}}(?:은|는|이|가)?)??{_TAIL_KO}", t)
    if m:
        first, each, each2, rate, verb, times, unit = m.groups()
        per = _EVERY_KO.get(each or "", "") or ("년" if each2 == "연" else "개월")
        unit = "개월" if unit == "달" else unit
        down = _re(r"줄|감소|떨어|내리").match(verb)
    else:
        m = _full(rf"(?:if )?(?:[a-z ]{{0,40}}?)(?:of |is |starts at )?[₩$]?({_A}){_W} (?:and )?(?:(grows?|increases?|rises?|growing|shrinks?|falls?|decreases?|drops?)(?: by| at)?) ({_A})\s?(?:%|percent) "
                  rf"(?:per|a|every|each) (month|year|week|day|quarter),? (?:compounded,? )?(?:what (?:is it|will it be|is the \w+) )?(?:after|in|for) ({_A}) (month|year|week|day|quarter)s?(?:,? (?:what|how much)[a-z ]*)?", t)
        if not m:
            return None
        first, verb, rate, per, times, unit = m.groups()
        down = _re(r"shrink|fall|decreas|drop").match(verb)
    steps = _amt(times)
    in_year = {"년": 1, "분기": 4, "개월": 12, "year": 1, "quarter": 4, "month": 12}
    if per != unit:
        if per not in in_year or unit not in in_year:
            return None
        steps = steps * in_year[per] / in_year[unit]
    if steps.denominator != 1 or not 0 <= steps <= MAX_PERIODS:
        return None
    by = (100 - _amt(rate) if down else 100 + _amt(rate)) / 100
    try:
        value = _amt(first) * arith.power(by, steps)
    except arith.ParseError:
        return _TOO_BIG
    if value > 10 ** 30:
        return _TOO_BIG
    money = bool(_re(r"원|₩|won").search(t))
    value = Fraction(math.floor(value + Fraction(1, 2))) if money and value >= 100 else value
    sign = "-" if down else "+"
    return _result(t, value, f"{_n(_amt(first))}에 {sign}{_n(_amt(rate))}%를 {_n(steps)}번 곱해서 이어 계산했습니다.",
                   f"I applied {sign}{_n(_amt(rate))}% to {_n(_amt(first))} {_n(steps)} times, each on the result before.")


def _wage(t: str) -> Optional[Answer]:
    per = {"시급": "시간", "일당": "일", "주급": "주", "월급": "개월", "월세": "개월", "단가": "개"}
    m = _full(rf"({'|'.join(per)})(?:은|는|이|가)?\s*({_A}){_W}(?:으로|로|에|이고|인데|,|이면|일 ?때|짜리)?\s*({_A})\s?(시간|일|주|개월|달|개)(?:을|를|만)?\s*(?:일하|근무하|일했으|내|사|팔|하)?(?:면|으면)?{_TAIL_KO}", t)
    if m and per[m.group(1)] == ("개월" if m.group(4) == "달" else m.group(4)):
        return _result(t if _won(t)[0] else t + "원", _amt(m.group(2)) * _amt(m.group(3)), "세금과 수당은 넣지 않았습니다." if m.group(1) not in ("단가", "월세") else "")
    m = _full(rf"{_HEAD_EN}(?:the pay for |pay for )?({_A}) (?:hours?|days?|weeks?)(?: of work)? at [₩$]?({_A}){_W} (?:an hour|per hour|a day|per day|a week|per week)", t)
    if m:
        return _result(t, _amt(m.group(1)) * _amt(m.group(2)), "", "Taxes and allowances are not included.")
    return None


# --- days from today -------------------------------------------------------------------------------------------------------
_NEAR = {"오늘": 0, "지금": 0, "현재": 0, "today": 0, "now": 0, "내일": 1, "tomorrow": 1, "모레": 2, "어제": -1, "yesterday": -1}
_NEAR_RE = "|".join(_NEAR)
_WAY_KO = r"(뒤|후|이후|전|이전|지나면)"
_DAY_TAIL = r"(?:에는|에|엔|는|은|가|이|로|의)?\s*(?:날짜(?:는|가)?|며칠|몇 ?월 ?며칠|몇 ?일|언제|무슨 ?요일|알려|계산해|구해)?[가-힣 ]{0,12}"


def _shift(day: datetime.date, n: int, unit: str) -> datetime.date:
    if unit in ("개월", "달", "month", "months", "년", "year", "years"):
        months = day.year * 12 + day.month - 1 + n * (12 if unit in ("년", "year", "years") else 1)
        year, month = divmod(months, 12)
        return datetime.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))
    if unit in ("영업일", "평일", "business days", "business day", "weekdays"):
        step, left = (1 if n >= 0 else -1), abs(n)
        while left:
            day += datetime.timedelta(step)
            left -= day.weekday() < 5
        return day
    return day + datetime.timedelta(n * (7 if unit in ("주", "주일", "week", "weeks") else 1))


def _full_day(day: datetime.date) -> Tuple[str, str]:
    return f"{day.isoformat()} {_DAYS_KO[day.weekday()]}요일", f"{day.isoformat()}, a {_DAYS_EN[day.weekday()]}"


def _today(t: str) -> Optional[Answer]:
    now = datetime.date.today()
    base_ko, base_en = f"기준일은 오늘({now.isoformat()})입니다.", f"Today is {now.isoformat()}."
    m = _full(rf"(?:({_NEAR_RE})\s*(?:부터|에서|로부터|기준(?:으로)?|날짜로)?\s*)?(?:(영업일|평일)(?: ?기준)?(?:으로)?\s*)?(\d{{1,6}})\s?(영업일|일|주일|주|개월|달|년)\s*{_WAY_KO}{_DAY_TAIL}", t)
    if m:
        near, work, n, unit, way = m.groups()
        if _re(r"[월화수목금토일]요일").search(t):
            return None  # "2주 뒤 금요일": that Friday, not the day two weeks from now (see goa.days)
        if not near and not _re(r"며칠|몇|언제|요일|날짜").search(t):
            return None
        sign = -1 if way in ("전", "이전") else 1
    else:
        m = _full(rf"(?:{_HEAD_EN}|when is |what (?:date|day) (?:is|was|will be|is it) )(\d{{1,6}}) (business days?|weekdays|days?|weeks?|months?|years?) (after|from|before) ({_NEAR_RE})", t)
        if not m:
            return _until(t, now, base_ko, base_en)
        n, unit, way, near = m.groups()
        work, sign = "", -1 if way == "before" else 1
    if int(n) > MAX_DAYS:
        return _TOO_BIG
    unit = work if work and unit == "일" else unit
    day, how = _full_day(_shift(now + datetime.timedelta(_NEAR.get(near or "오늘", 0)), sign * int(n), unit)), ("", "")
    if unit in ("영업일", "평일", "business days", "business day", "weekdays"):
        how = (" 토요일과 일요일은 뺐고, 공휴일은 반영하지 않았습니다.", " Weekends are left out; public holidays are not considered.")
    return Answer(f"{day[0]}입니다. {base_ko}{how[0]}", f"That is {day[1]}. {base_en}{how[1]}")


def _until(t: str, now: datetime.date, base_ko: str, base_en: str) -> Optional[Answer]:
    m = _full(r"(?:오늘부터 |지금부터 )?(?:(올해|내년) )?(\d{1,2})월 ?(\d{1,2})일까지(?:는|은)?\s*(?:총 ?)?(?:며칠|몇 ?일)(?:이나|이)?\s*(?:남았|남아|남은|이야|이지|야|걸|인)?[가-힣 ]{0,8}", t)
    if not m:
        return None
    which, month, date = m.groups()
    day = datetime.date(now.year + (which == "내년"), int(month), int(date))
    if day < now and not which:
        day = datetime.date(now.year + 1, int(month), int(date))
    n = (day - now).days
    if n < 0:
        return Answer(f"{_full_day(day)[0]}은 {_n(-n)}일 전에 지났습니다. {base_ko}", f"{_full_day(day)[1]} was {_n(-n)} days ago. {base_en}")
    return Answer(f"{_full_day(day)[0]}까지 {_n(n)}일 남았습니다. {base_ko}", f"There are {_n(n)} days until {_full_day(day)[1]}. {base_en}")


_READERS = [_today, _power, _lists, _compound, _wage]


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a sum of one of these kinds, or None when `text` is something else."""
    return _answer(text, lang, _READERS)
