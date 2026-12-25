"""Questions of everyday counting, asked in one sentence and answered at once: shares by a ratio, hours between two times,
days until a day, areas, number theory, combinations, chances, and what goes up or down in proportion.

Like `calculator`, whose helpers it uses: every reader matches the whole sentence with every number it needs, nothing is
stored, and what was assumed is said. Factorials, combinations and factors have caps, so no question can hang."""
from __future__ import annotations

import datetime
import math
import re
from fractions import Fraction
from typing import Any, List, Optional, Sequence, Tuple

from . import days, i18n
from .calculator import MAX_CHARS, _A, _DAYS_EN, _DAYS_KO, _HEAD_EN, _TAIL_KO, _W, Answer, NeedsFact, _amt, _full, _n, _re, _result, _won
from .calculator import answer as _answer
from .patterns import lazy

MAX_FACTORED = 10 ** 12
MAX_CHOSEN = 1000        # things to choose from, and the largest factorial
MAX_DICE = 20
_TOO_BIG = Answer("수가 너무 커서 계산하지 않았습니다. 더 작은 수로 알려 주세요.", "Those numbers are too large to work out here. Please use smaller ones.")
_I = r"(\d{1,18})"
_WORDS = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "한": 1, "하나": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_K = r"(\d{1,9}|" + "|".join(_WORDS) + ")"
_END_KO = r"(?:은|는|이|가|을|를|의)?\s*(?:얼마|몇|뭐|무엇|구해|알려|계산해|어떻게 ?돼|되|찾아|말해)?[가-힣 ]{0,10}"


def _k(text: str) -> int:
    return _WORDS[text] if text in _WORDS else int(text)


def _pick(patterns: Sequence[str], t: str) -> Optional["re.Match[str]"]:
    return next((m for m in (_full(p, t) for p in patterns) if m), None)


def _large(n: int) -> str:
    """A whole number in full, or its first digits when it is long."""
    text = str(n)
    return f"{n:,}" if len(text) <= 30 else f"{text[0]}.{text[1:7]} × 10^{len(text) - 1}"


# --- shares, proportion ---------------------------------------------------------------------------------------------------------
def _ratio(t: str) -> Optional[Answer]:
    r = r"(\d+(?:\.\d+)?(?:\s?(?::|대)\s?\d+(?:\.\d+)?){1,9})"
    m = _pick((rf"({_A}){_W}(?:을|를)?\s*{r}\s*(?:의\s*)?(?:비율|비)?\s*(?:으로|로|대로)?\s*(?:나누|나눠|나눈|분배|배분|쪼개|갈라)[가-힣 ]*",
               rf"{_HEAD_EN}(?:split|divide|share|allocate|distribute) [₩$]?({_A}){_W} (?:(?:in|into|by|at|with) )?(?:a |the )?(?:ratio (?:of )?)?{r}(?: ratio)?"), t)
    if not m:
        return None
    total, parts = _amt(m.group(1)), [Fraction(x) for x in re.split(r"\s?(?::|대)\s?", m.group(2))]
    if not sum(parts):
        raise ZeroDivisionError
    shares = [total * p / sum(parts) for p in parts]
    ko, en = _won(t)
    if total.denominator == 1 and (ko or total >= 100) and any(x.denominator != 1 for x in shares):  # whole units that still add up
        whole = [math.floor(x) for x in shares]
        for i in sorted(range(len(shares)), key=lambda i: whole[i] - shares[i])[:int(total) - sum(whole)]:
            whole[i] += 1
        said = [i18n.number(x) for x in whole]
        return Answer(", ".join(x + ko for x in said) + "입니다. 1 단위로 반올림하고 합계는 맞췄습니다.", "That is " + ", ".join(x + en for x in said) + ", rounded so that they still add up.")
    return Answer(", ".join(_n(x) + ko for x in shares) + "입니다.", "That is " + ", ".join(_n(x) + en for x in shares) + ".")


_COUNTED = r"(개|대|명|장|권|병|잔|박스|세트|벌|팩|봉지|마리|통|kg|g|l|리터|km|m|시간|일|달러|유로|엔|위안|파운드|근|평)"


def _proportion(t: str) -> Optional[Answer]:
    """"사과 3개에 1000원이면 12개는 얼마야?", "1달러 1380원일 때 250달러는?", "... 5000원으로 몇 개 살 수 있어?"."""
    first = rf"(?:[가-힣]{{1,8}}\s+)?({_A})\s?{_COUNTED}\s*(?:에|당|가|이|은|는|=)?\s*({_A})\s?원\s*(?:이면|일 ?때|이라면|이고|인데|이니까|,|짜리면|할 ?때|하면)\s*,?\s*(?:[가-힣]{{1,8}}\s+)?"
    m = _full(first + rf"({_A})\s?{_COUNTED}\s*(?:은|는|이면|를|을|에|이|가|면|의 ?가격은|사면|를 ?사면|을 ?사면)?{_TAIL_KO}", t)
    if m:
        a, unit, price, b, unit2 = m.groups()
        if unit != unit2:
            return None
        value = _amt(price) * _amt(b) / _amt(a)
        return Answer(f"{_n(value)}원입니다. 1{unit}에 {_n(_amt(price) / _amt(a))}원으로 계산했습니다.", f"That is {_n(value)} won, at {_n(_amt(price) / _amt(a))} each.")
    m = _full(first + rf"({_A})\s?원(?:은|이면|으로|어치는|으로는|어치면)?\s*(?:얼마나|최대)?\s*몇\s?{_COUNTED}[가-힣 ]*", t)
    if m:
        a, unit, price, money, unit2 = m.groups()
        if unit != unit2:
            return None
        value = _amt(money) * _amt(a) / _amt(price)
        whole = math.floor(value)
        left = "" if unit in ("달러", "유로", "엔", "위안", "파운드", "kg", "g", "l", "리터", "km", "m") or value == whole else f" 온전하게는 {_n(Fraction(whole))}{unit}입니다."
        return Answer(f"{_n(value)}{unit}입니다.{left}", f"That is {_n(value)}.")
    m = _full(rf"(?:if )?({_A}) ([a-z]+)(?: [a-z]+)? (?:cost|costs|is|are|sell for|go for) [₩$]?({_A}){_W}[,.]? (?:then )?(?:how much|what) (?:is|are|do|does|would|will|for)(?: the cost of| the price of)? ({_A})(?: ([a-z]+))?(?: (?:cost|be))?", t)
    if m:
        a, unit, price, b, unit2 = m.groups()
        if unit2 and unit2 != "cost" and unit2.rstrip("s") != unit.rstrip("s"):
            return None
        return _result(t, _amt(price) * _amt(b) / _amt(a), "", f"One is {_n(_amt(price) / _amt(a))}.")
    return None


def _workers(t: str) -> Optional[Answer]:
    unit = r"(일|시간|주|개월|달|분)"
    m = _pick((rf"{_I}\s?명(?:이서|이|으로|에서)?\s*({_A})\s?{unit}(?:이|에|간|동안)?\s*(?:걸리는|걸린|하는|끝내는|할 ?수 ?있는|걸리던|해야 ?하는) ?(?:일|작업|공사)(?:을|를|은)?,?\s*{_I}\s?명(?:이서|이|으로)?\s*(?:하면|일하면|이면|면|할 ?때|끝내면|달라붙으면)?\s*(?:며칠|몇|얼마나)[가-힣 ]*",
               rf"{_I}\s?명(?:이서|이|으로)?\s*(?:하면|일하면)?\s*({_A})\s?{unit}(?:이|에)?\s*(?:걸리면|걸리는데|걸려,?|걸린다면|걸렸으면),?\s*{_I}\s?명(?:이서|이|으로|은)?\s*(?:하면|일하면|이면|면)?\s*(?:며칠|몇|얼마나)[가-힣 ]*",
               rf"(?:if )?{_I} (?:people|workers|men|persons) (?:take|need|finish (?:it |a job )?in|do a job in|can do (?:it|a job) in) ({_A}) (days?|hours?|weeks?|months?),? (?:then )?how (?:long|many \w+) (?:do|does|would|will|for) {_I}(?: (?:people|workers|men|persons))?(?: (?:take|need))?"), t)
    if not m:
        return None
    people, time, unit_, others = m.groups()
    value = _amt(time) * int(people) / int(others)
    return Answer(f"{_n(value)}{unit_} 걸립니다. 모두 같은 속도로 일한다고 보았습니다.", f"It takes {_n(value)} {unit_.rstrip('s')}{'' if value == 1 else 's'}, if all work at the same speed.")


def _saved(t: str) -> Optional[Answer]:
    every = {"매달": "달", "매월": "달", "한 달에": "달", "달마다": "달", "매주": "주", "일주일에": "주", "매일": "일", "하루에": "일", "매년": "년", "month": "달", "week": "주", "day": "일", "year": "년"}
    m = _full(rf"(매달|매월|한 달에|달마다|매주|일주일에|매일|하루에|매년)\s*({_A}){_W}(?:씩|을|를)?\s*({_A})\s?(년|개월|달|주|일)(?:간|동안|만)?\s*(?:을|를)?\s*(?:꾸준히 )?(?:모으|모아|저축하|저금하|저축|적립하|넣으|내|쓰)(?:면|서|으면)?\s*(?:총|모두|전부|다)?{_TAIL_KO}", t)
    if m:
        per, amount, n, unit = m.groups()
    else:
        m = _full(rf"(?:if i |how much (?:is it |will i have |do i have )?if i )?(?:save|put away|set aside|saving) [₩$]?({_A}){_W} (?:a|per|every|each) (month|week|day|year) for ({_A}) (year|month|week|day)s?,?(?: how much[a-z ]*)?", t)
        if not m:
            return None
        amount, per, n, unit = m.groups()
    a, b = every[per], every.get(unit, "달" if unit == "개월" else unit)
    per_year = {"년": Fraction(1), "달": Fraction(12), "주": Fraction(52), "일": Fraction(365)}
    if a == b:
        times = _amt(n)
    elif {a, b} == {"일", "주"}:
        times = _amt(n) * (7 if a == "일" else Fraction(1, 7))
    else:
        times = _amt(n) * per_year[a] / per_year[b]
    return _result(t, _amt(amount) * times, f"{_n(times)}번 모은 원금이고, 이자는 넣지 않았습니다.", f"That is {_n(times)} deposits, with no interest counted.")


def _discount(t: str) -> Optional[Answer]:
    m = _pick((rf"(?:정가|원래 ?가격|원가|원래|정상가|가격)?(?:이|가|은|는)?\s*({_A}){_W}\s*(?:인데|짜리를|짜리|에서|이었는데|였는데|인 ?걸|인 ?것을|하는 ?걸)?,?\s*({_A}){_W}\s*(?:에|으로|로)?\s*(?:샀[가-힣]*|구매[가-힣]*|팔[가-힣]*|할인[가-힣]*|판매[가-힣]*|주고 ?샀[가-힣]*)[,.]?\s*(?:면\s*)?(?:할인율|몇 ?(?:%|퍼센트|프로)\s*(?:할인|싸))[가-힣 ]*",
               rf"(?:the )?(?:regular|original|list|full) price (?:is |was |of )?[₩$]?({_A}){_W}[,.]? (?:and |but )?(?:i )?(?:paid|bought (?:it )?(?:for|at)|sale price(?: is)?|now) [₩$]?({_A}){_W}[,.]? (?:what(?:['’]s| is| was) the discount(?: rate)?|what percent off[a-z ]*)"), t)
    if not m:
        return None
    a, b = _amt(m.group(1)), _amt(m.group(2))
    rate = (a - b) / a * 100
    if rate < 0:
        return Answer(f"할인이 아니라 {_n(-rate)}% 더 비싸게 산 값입니다.", f"That is no discount: it is {_n(-rate)}% more.")
    return Answer(f"할인율은 {_n(rate)}%입니다. {_n(a - b)}원 싸게 산 값입니다.", f"The discount is {_n(rate)}%: {_n(a - b)} less.")


# --- time -----------------------------------------------------------------------------------------------------------------------
_LASTING = r"((?:\d+(?:\.\d+)?\s?시간)?\s?(?:\d+\s?분)?\s?(?:\d+\s?초)?|(?:\d+(?:\.\d+)?\s?(?:hours?|hrs?|h))?(?:\s?(?:and )?\d+\s?(?:minutes?|mins?|m))?(?:\s?(?:and )?\d+\s?(?:seconds?|secs?|s))?)"


def _seconds(text: str) -> Optional[Fraction]:
    m = _re(r"\s*(?:(\d+(?:\.\d+)?)\s?(?:시간|hours?|hrs?|h))?\s?(?:and )?(?:(\d+)\s?(?:분|minutes?|mins?|m))?\s?(?:and )?(?:(\d+)\s?(?:초|seconds?|secs?|s))?\s*").fullmatch(text)
    return Fraction(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0) if m and any(m.groups()) else None


def _lasting(s: Fraction) -> Tuple[str, str]:
    """A length of time in hours, minutes and seconds, with the hours as one number when they are not whole."""
    sign, total = ("-" if s < 0 else ""), abs(round(s))
    h, rest = divmod(total, 3600)
    parts = [(h, "시간", "hour"), (rest // 60, "분", "minute"), (rest % 60, "초", "second")]
    ko = " ".join(f"{n:,}{u}" for n, u, _ in parts if n) or "0분"
    en = " ".join(f"{n:,} {u}{'' if n == 1 else 's'}" for n, _, u in parts if n) or "0 minutes"
    more = f"({_n(Fraction(total, 3600))}" if h and rest else ""
    return sign + ko + (more + "시간)" if more else ""), sign + en + (" " + more + " hours)" if more else "")


def _add_time(t: str) -> Optional[Answer]:
    m = _pick((rf"{_LASTING}\s*(더하기|빼기|\+|-)\s*{_LASTING}{_TAIL_KO}", rf"{_LASTING}(?:에|에서|에다)?\s+{_LASTING}(?:을|를)?\s*(더하|빼)(?:면|기|서)?{_TAIL_KO}", rf"{_HEAD_EN}{_LASTING} (plus|minus|\+|-) {_LASTING}"), t)
    if not m:
        return None
    a, b, c = m.groups()
    op, other = (b, c) if _seconds(b) is None else (c, b)
    x, y = _seconds(a), _seconds(other)
    if x is None or y is None:
        return None
    ko, en = _lasting(x - y if op in ("빼기", "-", "빼", "minus") else x + y)
    return Answer(f"{ko}입니다.", f"That is {en}.")


_PART = r"(오전|오후|아침|새벽|낮|점심|밤|저녁)"
_CLOCK = rf"(?:{_PART}?\s?(\d{{1,2}})(?:시|:(?=\d\d))(?:\s?(\d{{1,2}})분?|\s?(반))?|(정오|자정))"
_CLOCK_EN = r"(?:(\d{1,2})(?::(\d\d))? ?(am|pm|a\.m\.?|p\.m\.?)?|(noon|midnight))"


def _clock(part: str, hour: str, minute: str, half: str, name: str) -> Optional[int]:
    """Minutes after midnight; an evening hour past twelve is after midnight ("밤 1시")."""
    if name:
        return 12 * 60 if name in ("정오", "noon") else 0
    h, m = int(hour), 30 if half else int(minute or 0)
    if h > 24 or m > 59 or part and h > 12 and part not in ("오후", "저녁", "밤", "낮"):
        return None
    if part in ("오전", "am", "새벽", "아침") and h == 12:
        h = 0
    elif part in ("오후", "저녁", "pm") and h < 12 or part in ("낮", "점심") and h < 7 or part == "밤" and 6 <= h < 12:
        h += 12
    elif part == "밤" and h == 12:
        h = 0
    return h * 60 + m


def _between(t: str) -> Optional[Answer]:
    rest = rf"(?:,?\s*(?:점심|휴게|휴식|쉬는)\s?(?:시간)?\s*{_LASTING}\s*(?:을|를)?\s*(?:빼고|제외하고|제외|빼면))?"
    m = _full(rf"{_CLOCK}\s*(?:부터|에서|~|-)\s*(다음 ?날|이튿날|익일|내일)?\s*{_CLOCK}\s*(?:까지)?(?:는|은|면|이면)?{rest}\s*(?:총|모두|전부)?\s*(?:몇\s?(?:시간|분)|얼마나|근무 ?시간|시간 ?(?:차이|계산))[가-힣 ]*", t)
    if m:
        g = m.groups()
        a, b, nextday, off = g[:5], g[6:11], bool(g[5]), g[11]
    else:
        m = _full(rf"{_HEAD_EN}(?:how (?:many hours|long|many minutes)(?: is it| are there| is there)?|the time|hours) (?:from|between) {_CLOCK_EN} (?:to|until|till|and) {_CLOCK_EN}( the next day| next day)?", t)
        if not m:
            return None
        g = m.groups()
        a, b = [((x[2] or "").replace(".", ""), x[0], x[1], "", x[3]) for x in (g[:4], g[4:8])]
        nextday, off = bool(g[8]), None
    x, y = _clock(*[v or "" for v in a]), _clock(*[v or "" for v in b])
    if x is None or y is None:
        return None
    ko = en = ""
    if nextday:
        y += 24 * 60
    elif y <= x:
        if not b[0] and not b[4] and y + 12 * 60 > x and int(b[1]) <= 12:
            y += 12 * 60
            ko, en = f" 끝나는 시각은 오후 {b[1]}시로 보았습니다.", f" I took the end as {b[1]} pm."
        else:
            y += 24 * 60
            ko, en = " 다음 날로 넘어가는 시간으로 계산했습니다.", " The end is on the next day."
    span = Fraction((y - x) * 60) - (_seconds(off) or 0 if off else 0)
    said = _lasting(span)
    return Answer(f"{said[0]}입니다.{ko}", f"That is {said[1]}.{en}")


def _calendar(t: str) -> Optional[Answer]:
    """Days until, and the date of, a day said in words (see `goa.days`)."""
    now = datetime.date.today()
    said = days.iso(t, now, feasts=True)
    for word, off in (("내일", 1), ("모레", 2), ("어제", -1), ("tomorrow", 1), ("yesterday", -1), ("오늘", 0)):
        said = _re(rf"(?<![가-힣a-z]){word}(?![가-힣]{{3}})(?=은|는|이|\s|$)").sub((now + datetime.timedelta(off)).isoformat(), said)
    date = r"(\d{4}-\d{2}-\d{2})"
    left = _pick((rf"(?:\S+부터 )?(?:올해 |이번 |다음 )?{date}까지(?:는|은)?\s*(?:이제 |앞으로 |총 )?(?:며칠|몇 ?일|얼마나|몇 ?밤)\s*(?:이나|이)?\s*(?:남|걸|이|야|더|있)?[가-힣 ]*", rf"{date}\s*(?:디데이|d-?day)[가-힣 ]*",
                  rf"{_HEAD_EN}(?:how many days|how long|days|number of days)(?: are(?: there)?| is it| left| are left| remain(?:ing)?)* (?:until|till|to|before) (?:the )?{date}"), said)
    if left:
        day = datetime.date.fromisoformat(left.group(1))
        n = (day - now).days
        if n == 0:
            return Answer(f"오늘({day})입니다.", f"It is today ({day}).")
        if n < 0:
            return Answer(f"{day}은 {_n(Fraction(-n))}일 전에 지났습니다.", f"{day} was {_n(Fraction(-n))} days ago.")
        return Answer(f"{day} {_DAYS_KO[day.weekday()]}요일까지 {_n(Fraction(n))}일 남았습니다. 기준일은 오늘({now})입니다.", f"{_n(Fraction(n))} days until {day}, a {_DAYS_EN[day.weekday()]}. Today is {now}.")
    when = _pick((rf"{date}(?:은|는|이|가|의)?\s*(?:날짜(?:가|는)?\s*)?(?:며칠|몇 ?월 ?며칠|언제|무슨 ?요일|몇 ?일|날짜)[가-힣 ]*", rf"{_HEAD_EN}(?:the )?(?:when is|what (?:date|day)(?: of the week)? (?:is|was|will be)|the date (?:of|on)|date of) ?(?:the |it )?{date}", rf"{_HEAD_EN}(?:the date )?(?:of |on )?{date}"), said)
    if when and said != t:
        day = datetime.date.fromisoformat(when.group(1))
        return Answer(f"{day} {_DAYS_KO[day.weekday()]}요일입니다.", f"That is {day}, a {_DAYS_EN[day.weekday()]}.")
    moon = days.moving(t)
    if moon and _re(rf"{re.escape(moon)}\s*(?:까지|은|는|이|가)?\s*(?:며칠|몇 ?일|언제|얼마나)[가-힣 ]*|(?:how many days (?:until|till|to)|when is) {re.escape(moon)}").fullmatch(t):
        raise NeedsFact(f"{i18n.josa(moon, '은/는')} 해마다 날짜가 달라서 제가 정할 수 없습니다. ‘2027-02-07까지 며칠 남았어?’처럼 날짜로 물어봐 주세요.",
                        f"The date of {moon} changes every year, so I don't assume one. Ask with the date, like “how many days until 2027-02-07?”.")
    return None


def _speed(t: str) -> Optional[Answer]:
    v = rf"(?:시속|평균 ?시속|속도)\s*({_A})\s?(?:km/h|km|킬로미터|킬로)?"
    d = rf"({_A})\s?(?:km|킬로미터|킬로)"
    how = r"\s*(?:몇 ?시간|몇 ?분|얼마나|시간이? ?얼마나)[가-힣 ]*"
    go = r"(?:가면|이동하면|달리면|가려면|갈 ?때|가는 ?데|가는데|운전하면|주행하면|이면|면)?"
    m = _pick((rf"{v}(?:로|으로)\s*{d}(?:를|을)?\s*{go}{how}", rf"{_HEAD_EN}how long (?:does it take |will it take |would it take |is it )?to (?:go|drive|travel|cover|run) (?P<d>{_A}) ?(?:km|kilometers?|miles?) (?:at|going) (?P<v>{_A}) ?(?:km/h|kph|kmh|mph|km an hour|km per hour|miles (?:an|per) hour)"), t)
    if m:
        speed, far = (m.group("v"), m.group("d")) if "d" in m.groupdict() else m.groups()
    else:
        m = _full(rf"{d}(?:를|을)?\s*{v}(?:로|으로)\s*{go}{how}", t)
        far, speed = m.groups() if m else ("", "")
    if m:
        ko, en = _lasting(_amt(far) / _amt(speed) * 3600)
        return Answer(f"{ko} 걸립니다.", f"It takes {en}.")
    m = _full(rf"{v}(?:로|으로)\s*{_LASTING}\s*(?:동안\s*)?(?:을|를)?\s*{go}\s*(?:몇 ?(?:km|킬로미터|킬로)|얼마나|거리)[가-힣 ]*", t) or _full(rf"{_HEAD_EN}how far (?:do i go |can i go |will i go |is it )?at (?:speed )?({_A}) ?(?:km/h|kph|kmh) (?:for|in) {_LASTING}", t)
    if m and _seconds(m.group(2)):
        far_ = _amt(m.group(1)) * _seconds(m.group(2)) / 3600  # type: ignore[operator]
        return Answer(f"{_n(far_)}km입니다.", f"That is {_n(far_)} km.")
    m = _full(rf"{d}(?:를|을)?\s*{_LASTING}\s*(?:만에|에|동안)\s*{go}\s*(?:갔으면|갔다면|달렸으면)?\s*(?:평균 ?)?(?:시속|속도|속력)[가-힣 ]*(?:몇[a-z가-힣 ]*|얼마[가-힣 ]*)?", t)
    if m and _seconds(m.group(2)):
        value = _amt(m.group(1)) / _seconds(m.group(2)) * 3600  # type: ignore[operator]
        return Answer(f"시속 {_n(value)}km입니다.", f"That is {_n(value)} km/h.")
    return None


# --- shapes ---------------------------------------------------------------------------------------------------------------------
_D = r"\d{1,12}(?:,\d{3})*(?:\.\d{1,9})?"     # "3m" is three metres here, not three million
_LEN = r"\s?(mm|cm|m|km|미터|센티(?:미터)?|센치)?"
_UNIT_NAME = {"미터": "m", "센티": "cm", "센티미터": "cm", "센치": "cm"}
_IN_M = {"mm": Fraction(1, 1000), "cm": Fraction(1, 100), "m": Fraction(1), "km": Fraction(1000)}


def _measured(value: Any, unit: str, power: int) -> Tuple[str, str]:
    unit = _UNIT_NAME.get(unit, unit)
    tail = f"{unit}{'²' if power == 2 else '³' if power == 3 else ''}" if unit else ""
    said = i18n.number(value) if isinstance(value, float) else _n(value)
    return f"{said}{tail}", f"{said}{' ' + tail if tail else ''}"


def _shapes(t: str) -> Optional[Answer]:
    side = r"(?:은|는|이|가|을|를|인|의|와|과|에|이고|,)?\s*"
    what = r"(넓이|면적|둘레|원주|부피|체적)"
    found: Optional[Tuple[str, str]] = None
    m = _pick((rf"(반지름|지름)(?:이|의)?\s*({_D}){_LEN}{side}(원|구|공)의?\s*{what}{_END_KO}", rf"(반지름|지름)(?:이|의)?\s*({_D}){_LEN}{side}(높이)(?:가|이)?\s*({_D}){_LEN}{side}원(?:기둥|뿔)의?\s*(부피){_END_KO}",
               rf"{_HEAD_EN}(?:the )?(area|circumference|perimeter|volume) of (?:a |the )?(circle|sphere) (?:with|of|that has) (?:a )?(radius|diameter)(?: of)? ({_D})(?: ?(mm|cm|m|km))?"), t)
    if m:
        g = m.groups()
        if len(g) == 7:
            r = float(_amt(g[1])) / (2 if g[0] == "지름" else 1)
            value = math.pi * r * r * float(_amt(g[4])) / (3 if "원뿔" in t else 1)
            found = _measured(round(value, 6), g[2] or "", 3)
        else:
            across, n, unit, shape, of = g if g[0] in ("반지름", "지름") else (g[2], g[3], g[4], g[1], g[0])
            r = float(_amt(n)) / (2 if across in ("지름", "diameter") else 1)
            ball = shape in ("구", "공", "sphere")
            if of in ("부피", "체적", "volume"):
                if not ball:
                    return None
                found = _measured(round(4 / 3 * math.pi * r ** 3, 6), unit or "", 3)
            elif of in ("둘레", "원주", "circumference", "perimeter"):
                found = _measured(round(2 * math.pi * r, 6), unit or "", 1)
            else:
                found = _measured(round(math.pi * r * r * (4 if ball else 1), 6), unit or "", 2)
        return Answer(f"{found[0]}입니다. 원주율은 3.14159…로 계산했습니다.", f"That is {found[1]}, with pi as 3.14159….")
    m = _pick((rf"(?:밑변)(?:이|의 ?길이가)?\s*({_D}){_LEN}{side}높이(?:가|이)?\s*({_D}){_LEN}{side}(?:직각 ?)?삼각형의?\s*(?:넓이|면적){_END_KO}",
               rf"{_HEAD_EN}(?:the )?area of (?:a |the )?triangle (?:with|of) (?:a )?base(?: of)? ({_D})(?: ?(mm|cm|m|km))?,? (?:and )?(?:a )?height(?: of)? ({_D})(?: ?(mm|cm|m|km))?"), t)
    if m and (m.group(2) or m.group(4)) == (m.group(4) or m.group(2)):
        found = _measured(_amt(m.group(1)) * _amt(m.group(3)) / 2, m.group(2) or m.group(4) or "", 2)
        return Answer(f"{found[0]}입니다.", f"That is {found[1]}.")
    m = _full(rf"가로(?:가|는)?\s*({_D}){_LEN}{side}세로(?:가|는)?\s*({_D}){_LEN}{side}(?:높이(?:가|는)?\s*({_D}){_LEN}{side})?(?:인 ?)?(?:직사각형|사각형|방|땅|거실|집|상자|박스|공간|벽|종이|화면|밭)?(?:의|은|는|이면|면)?\s*(넓이|면적|둘레|부피|체적|몇 ?평|몇 ?(?:㎡|m2|제곱미터))[가-힣 ]*", t)
    if m:
        a, ua, b, ub, c, uc, of = m.groups()
        units = [_UNIT_NAME.get(u, u) for u in (ua, ub, uc) if u]
        unit = units[-1] if units else ""
        if len(set(units)) > 1:
            return None
        x, y = _amt(a), _amt(b)
        if c or of in ("부피", "체적"):
            if not c or of not in ("부피", "체적"):
                return None
            found = _measured(x * y * _amt(c), unit, 3)
        elif of == "둘레":
            found = _measured(2 * (x + y), unit, 1)
        elif of in ("넓이", "면적"):
            found = _measured(x * y, unit, 2)
        else:
            square = x * y * _IN_M[unit or "m"] ** 2
            if "평" in of:
                return Answer(f"{_n(square * 121 / 400)}평입니다. 넓이는 {_n(square)}㎡이고 1평은 3.3058㎡입니다.", f"That is {_n(square * 121 / 400)} pyeong ({_n(square)} m²).")
            return Answer(f"{_n(square)}㎡입니다.", f"That is {_n(square)} m².")
        return Answer(f"{found[0]}입니다.", f"That is {found[1]}.")
    m = _full(rf"(?:한 ?변(?:이|의 ?길이가)?)\s*({_D}){_LEN}{side}(?:정사각형)의?\s*(넓이|면적|둘레){_END_KO}", t)
    if m:
        found = _measured(_amt(m.group(1)) * 4, m.group(2) or "", 1) if m.group(3) == "둘레" else _measured(_amt(m.group(1)) ** 2, m.group(2) or "", 2)
        return Answer(f"{found[0]}입니다.", f"That is {found[1]}.")
    m = _full(rf"{_HEAD_EN}(?:the )?(area|perimeter) of (?:a |the )?(?:rectangle|room|square)(?: that is| with sides| of)? ({_D})(?: ?(mm|cm|m|km))? (?:by|x|and) ({_D})(?: ?(mm|cm|m|km))?", t)
    if m:
        of, a, ua, b, ub = m.groups()
        x, y = _amt(a), _amt(b)
        found = _measured(2 * (x + y), ua or ub or "", 1) if of == "perimeter" else _measured(x * y, ua or ub or "", 2)
        return Answer(f"{found[0]}입니다.", f"That is {found[1]}.")
    return None


# --- whole numbers --------------------------------------------------------------------------------------------------------------
def _series(t: str) -> Optional[Answer]:
    m = _pick((rf"{_I}\s*(?:부터|에서|~)\s*{_I}\s*까지(?:의)?\s*(?:모든\s*)?(자연수|정수|숫자|수|홀수|짝수)?(?:를|을|의|만)?\s*(?:모두|다|전부|쭉)?\s*(?:더하|더한|합)(?:면|해|한|계|은|치면|친)?(?:\s*(?:값|수))?{_TAIL_KO}",
               rf"{_HEAD_EN}(?:the )?(?:sum of|add|add up|sum)(?: all)?(?: the)?(?: (numbers|integers|odd numbers|even numbers))?(?: from)? {_I} (?:to|through) {_I}"), t)
    if not m:
        return None
    g = m.groups()
    a, b, kind = (g[0], g[1], g[2] or "") if g[0] and g[0].isdigit() else (g[1], g[2], g[0] or "")
    x, y = sorted((int(a), int(b)))
    step = 1
    if kind[:1] in ("홀", "짝", "o", "e"):
        odd, step = kind[0] in "홀o", 2
        x, y = x + (x % 2 != odd), y - (y % 2 != odd)
    n = (y - x) // step + 1 if y >= x else 0
    return Answer(f"{_n(Fraction((x + y) * n, 2)) if n else 0}입니다. 수 {n:,}개를 더했습니다.", f"That is {_n(Fraction((x + y) * n, 2)) if n else 0}, the sum of {n:,} numbers.")


_INTS = rf"(\d{{1,18}}(?:(?:\s*,\s*(?:and )?|\s*(?:와|과|랑|이랑|하고)\s*|\s+and\s+|\s+)\d{{1,18}}){{1,19}})"


def _common(t: str) -> Optional[Answer]:
    kinds = r"(최대 ?공약수|최소 ?공배수|gcd|lcm|gcf|greatest common (?:divisor|factor)|least common multiple)"
    m = _full(rf"{_INTS}\s*(?:의)?\s*{kinds}{_END_KO}", t) or _full(rf"{_HEAD_EN}(?:the )?{kinds} (?:of|for|between) {_INTS}", t)
    if not m:
        return None
    a, b = m.groups()
    said, kind = (a, b) if a[0].isdigit() else (b, a)
    nums = [int(x) for x in re.findall(r"\d+", said)]
    if 0 in nums:
        return None
    out = nums[0]
    great = kind.startswith(("최대", "g"))
    for x in nums[1:]:
        out = math.gcd(out, x) if great else out * x // math.gcd(out, x)
    return Answer(f"{'최대공약수' if great else '최소공배수'}는 {_large(out)}입니다.", f"The {'greatest common divisor' if great else 'least common multiple'} is {_large(out)}.")


def _factors(n: int) -> List[Tuple[int, int]]:
    out, p = [], 2
    while p * p <= n:
        k = 0
        while n % p == 0:
            n, k = n // p, k + 1
        if k:
            out.append((p, k))
        p += 1 if p == 2 else 2
    return out + ([(n, 1)] if n > 1 else [])


def _primes(t: str) -> Optional[Answer]:
    m = _full(rf"{_I}\s*(?:은|는|이|가)?\s*소수\s*(?:야|이야|인가요?|인지[가-힣 ]*|니|일까요?|이에요|예요|입니까|맞아요?|맞나요?|인가)?", t) or _full(rf"(?:is )?{_I} (?:is )?(?:a )?prime(?: number)?", t)
    if m:
        n = int(m.group(1))
        if n > MAX_FACTORED:
            return _TOO_BIG
        f = _factors(n)
        if len(f) == 1 and f[0][1] == 1:
            return Answer(f"네, {i18n.josa(f'{n:,}', '은/는')} 소수입니다. 1과 자기 자신으로만 나누어떨어집니다.", f"Yes, {n:,} is a prime: only 1 and itself divide it.")
        if n < 2:
            return Answer(f"아니요, {i18n.josa(str(n), '은/는')} 소수가 아닙니다. 소수는 2부터입니다.", f"No, {n} is not a prime. Primes begin at 2.")
        return Answer(f"아니요, {i18n.josa(f'{n:,}', '은/는')} {i18n.josa(f'{f[0][0]:,}', '으로/로')} 나누어떨어져 소수가 아닙니다({n:,} = {f[0][0]:,} × {n // f[0][0]:,}).", f"No, {n:,} is not a prime: it is {f[0][0]:,} × {n // f[0][0]:,}.")
    m = _full(rf"{_I}\s*(?:을|를|의)?\s*소인수\s?(?:분해)?{_END_KO}(?:해 ?줘|하면)?", t) or _full(rf"{_HEAD_EN}(?:the )?(?:prime )?(?:factori[sz]e|factori[sz]ation of|factors of) {_I}(?: into primes)?", t)
    if m:
        n = int(m.group(1))
        if n > MAX_FACTORED:
            return _TOO_BIG
        if n < 2:
            return Answer(f"{i18n.josa(str(n), '은/는')} 소인수분해할 수 없습니다. 2 이상의 수로 알려 주세요.", f"{n} has no prime factors. Use a number from 2 on.")
        said = " × ".join(f"{p:,}^{k}" if k > 1 else f"{p:,}" for p, k in _factors(n))
        return Answer(f"{n:,} = {said}입니다.", f"{n:,} = {said}.")
    m = _full(rf"{_I}\s*의\s*약수{_END_KO}", t) or _full(rf"{_HEAD_EN}(?:the )?divisors of {_I}", t)
    if m:
        n = int(m.group(1))
        if n > MAX_FACTORED:
            return _TOO_BIG
        if n < 1:
            return None
        found = [1]
        for p, k in _factors(n):
            found = [x * p ** e for x in found for e in range(k + 1)]
        found.sort()
        shown = ", ".join(f"{x:,}" for x in found[:40]) + (" …" if len(found) > 40 else "")
        return Answer(f"약수는 {len(found)}개입니다: {shown}.", f"There are {len(found)} divisors: {shown}.")
    return None


_BASES = {"2": 2, "8": 8, "10": 10, "16": 16, "이": 2, "팔": 8, "십": 10, "십육": 16, "hex": 16, "hexadecimal": 16, "binary": 2, "octal": 8, "decimal": 10}


def _bases(t: str) -> Optional[Answer]:
    into = r"(2|8|10|16|이|팔|십육|십) ?진(?:수|법)"
    m = _full(rf"(?:{into}\s*)?(?:0[xb])?([0-9a-f]{{1,40}})(?:을|를|은|는)?\s*{into}(?:로|으로)?{_END_KO}(?:면|하면|바꾸면|바꿔 ?줘|변환[가-힣 ]*|표현[가-힣 ]*)?", t)
    if m:
        source, digits, target = m.groups()
    else:
        m = _full(rf"{_HEAD_EN}(?:convert )?(?:(hex|hexadecimal|binary|octal|decimal) )?(?:0[xb])?([0-9a-f]{{1,40}}) (?:in|to|into|as) (hex|hexadecimal|binary|octal|decimal)", t)
        if not m:
            return None
        source, digits, target = m.groups()
    base = _BASES[source] if source else 16 if "0x" in t else 2 if "0b" in t else 10
    n, to = int(digits, base), _BASES[target]
    out = {2: f"{n:b}", 8: f"{n:o}", 10: f"{n:,}", 16: f"{n:X}"}[to]
    return Answer(f"{to}진수로 {out}입니다.", f"In base {to} that is {out}.")


# --- counting and chance --------------------------------------------------------------------------------------------------------
def _ways(t: str) -> Optional[Answer]:
    thing = r"(?:명|개|장|가지|권|팀|곳|사람|자리)?"
    m = _pick((rf"{_I}\s*(?:의\s*)?(?:팩토리얼|계승){_END_KO}", rf"{_I} ?!", rf"{_HEAD_EN}(?:the )?(?:factorial of {_I}|{_I} factorial)"), t)
    if m:
        n = int(next(g for g in m.groups() if g))
        if n > MAX_CHOSEN:
            return _TOO_BIG
        return Answer(f"{_large(math.factorial(n))}입니다.", f"That is {_large(math.factorial(n))}.")
    ordered = bool(_re(r"순열|순서|줄|일렬|배열|세우|회장|permutation|arrang|in order|line up").search(t))
    m = _full(rf"(?:서로 다른 )?(?:[가-힣]{{1,6}} )?{_I}\s?{thing}(?:의 ?[가-힣]{{1,6}})?\s*(?:중(?:에서|에)?|에서|가운데)\s*(?:순서대로 |순서 ?있게 )?(?:[가-힣]{{1,6}}(?:과|와|,) ?[가-힣]{{1,6}} )?{_I}\s?{thing}(?:을|를)?\s*(?:순서대로 |골라 |뽑아 )?(?:뽑|고르|선택|골라|세우|줄|일렬|나열|배열)[가-힣 ]*(?:경우의? ?수|방법(?:의 ?수)?|가짓수|조합|순열|몇 ?가지){_END_KO}", t) \
        or _full(rf"{_I} ?(?:c|p|combination|permutation) ?{_I}{_END_KO}", t)
    if m:
        n, r = int(m.group(1)), int(m.group(2))
        ordered = ordered or bool(_re(r"\d ?p ?\d").match(t))
    else:
        m = _full(rf"{_HEAD_EN}(?:how many ways (?:are there )?(?:can (?:i|you|we) |to )|(?:the )?number of ways to )(?:choose|pick|select|arrange|order) {_I}(?: [a-z]+)? (?:out of|from|of)(?: a group of)? {_I}(?: [a-z]+)?", t)
        n, r = (int(m.group(2)), int(m.group(1))) if m else (0, 0)
    if m:
        if n > MAX_CHOSEN:
            return _TOO_BIG
        if r > n:
            return Answer(f"{n}에서 {i18n.josa(str(r), '을/를')} 뽑을 수 없어 0가지입니다.", f"There is no way to take {r} out of {n}: 0.")
        value = math.factorial(n) // math.factorial(n - r) // (1 if ordered else math.factorial(r))
        return Answer(f"{_large(value)}가지입니다. 순서를 {'따졌습니다' if ordered else '따지지 않았습니다'}.", f"There are {_large(value)} ways, {'in order' if ordered else 'order not counted'}.")
    m = _full(rf"{_I}\s?{thing}(?:을|를|이|가)?\s*(?:한 ?줄로|일렬로|줄)\s*(?:세우|서|나열|배열)[가-힣 ]*(?:경우의? ?수|방법(?:의 ?수)?|몇 ?가지){_END_KO}", t) or _full(rf"{_HEAD_EN}(?:how many ways (?:are there )?(?:can (?:i|you|we) |to ))(?:arrange|order|line up) {_I}(?: [a-z]+)?(?: in a (?:row|line))?", t)
    if m:
        n = int(m.group(1))
        return _TOO_BIG if n > MAX_CHOSEN else Answer(f"{_large(math.factorial(n))}가지입니다.", f"There are {_large(math.factorial(n))} ways.")
    return None


def _chance_said(good: int, all_: int) -> Answer:
    p = Fraction(good, all_)
    shown = "0" if not p else "1" if p == 1 else f"{p.numerator:,}/{p.denominator:,}"
    pct = float(p) * 100
    digits = f"{pct:.2f}".rstrip("0").rstrip(".") if pct >= 0.01 or not p else f"{pct:.2g}"
    return Answer(f"확률은 {shown}({digits}%)입니다.", f"The probability is {shown} ({digits}%).")


def _more_or_less(word: str) -> Any:
    w = word or ""
    return (lambda x, n: x >= n) if w in ("이상", "at least", "or more", "or higher") else (lambda x, n: x <= n) if w in ("이하", "at most", "or less", "or lower") else (lambda x, n: x > n) if w in ("초과", "more than") else \
        (lambda x, n: x < n) if w in ("미만", "less than") else (lambda x, n: x == n)


def _chance(t: str) -> Optional[Answer]:
    if not _re(r"확률|가능성|probability|chance|odds").search(t):
        return None
    bound = r"(이상|이하|초과|미만)?"
    m = _full(rf"주사위(?:를|을)?\s*(?:{_K}\s?(?:개|번|차례)(?:를|을)?)?\s*(?:동시에\s*|연속으로\s*)?(?:던|굴)[가-힣]*\s*(?:때\s*)?,?\s*(?:나온\s*)?(?:두\s*)?(?:눈의?\s*|수의?\s*)?(합(?:이|계가)?\s*)?{_I}\s*{bound}(?:이|가)?\s*(?:일|될|나올|인|나오는|되는)?\s*(?:확률|가능성){_END_KO}", t)
    if m:
        dice, total, n, how = _k(m.group(1)) if m.group(1) else 1, bool(m.group(2)), int(m.group(3)), m.group(4)
        if dice > 1 and not total:
            return None
    else:
        m = _full(rf"{_HEAD_EN}(?:the )?(?:probability|chance|odds) (?:of|that) (?:rolling|getting|throwing) (?:a |an )?(?:(?:sum|total) of )?(at least |at most |more than |less than )?{_I} (?:with|on|from|when rolling|rolling|using) {_K} (?:six-sided )?(?:dice|die)", t)
        if m:
            dice, n, how = _k(m.group(3)), int(m.group(2)), (m.group(1) or "").strip()
    if m:
        if not 1 <= dice <= MAX_DICE:
            return _TOO_BIG
        ways = {0: 1}
        for _ in range(dice):
            nxt: dict = {}
            for s, c in ways.items():
                for face in range(1, 7):
                    nxt[s + face] = nxt.get(s + face, 0) + c
            ways = nxt
        fits = _more_or_less(how or "")
        return _chance_said(sum(c for s, c in ways.items() if fits(s, n)), 6 ** dice)
    face = r"(앞면|뒷면|앞|뒤|숫자면|그림면)"
    m = _full(rf"동전(?:을|를)?\s*{_K}\s?(?:번|개|회|차례)(?:를|을)?\s*(?:연속으로\s*|동시에\s*)?(?:던|튕)[가-힣]*\s*(?:때\s*)?,?\s*(?:(모두|전부|다|적어도 ?{_K} ?(?:번|개)(?:은|는)?|{_K} ?(?:번|개)(?:만)? ?{bound}?)\s*)?{face}(?:이|만|가)?\s*(?:{_K}\s?(?:번|개)\s?{bound})?\s*(?:이|가)?\s*(?:일|나올|나오는|될|인)?\s*(?:확률|가능성){_END_KO}", t)
    if m:
        flips, lead, least, exact, how, _, after, how2 = m.groups()
        n, said = _k(flips), lead or ""
        want, how = (n, "") if said in ("모두", "전부", "다") else (_k(least), "이상") if least else (_k(exact), how or "") if exact else (_k(after), how2 or "") if after else (n if n == 1 else -1, "")
    else:
        m = _full(rf"{_HEAD_EN}(?:the )?(?:probability|chance|odds) (?:of|that) (?:getting |flipping |tossing )?(all|(?:at least |at most |exactly )?{_K}) (?:heads?|tails?) (?:in|with|from|on|out of) {_K} (?:coin )?(?:flips?|tosses|toss|coins?|throws?)", t)
        if not m:
            return None
        n = _k(m.group(3))
        want, how = (n, "") if m.group(1) == "all" else (_k(m.group(2)), next((w for w in ("at least", "at most") if m.group(1).startswith(w)), ""))
    if want < 0:
        return None
    if n > MAX_CHOSEN:
        return _TOO_BIG
    fits = _more_or_less(how)
    return _chance_said(sum(math.comb(n, k) for k in range(n + 1) if fits(k, want)), 2 ** n)


_READERS = [_ratio, _proportion, _workers, _saved, _discount, _add_time, _between, _calendar, _speed, _shapes, _series, _common, _primes, _bases, _ways, _chance]


# Two numbers, or a word one of the readers needs. Their patterns take 45 ms to compile, which "예산 50만원으로 해줘" need not wait for.
_MAY_BE = lazy(r"\d\D+\d|얼마|몇|며칠|언제|요일|날짜|말일|무엇|뭐|소수|소인수|약수|배수|진수|팩토리얼|지름|변|넓이|둘레|부피|주사위|동전|확률|경우의|"
               r"\b(?:what|when|how|which|is|are|prime|factors?|factorial|divisors?|binary|hex\w*|octal|decimal|radius|diameter|side|area|dice|die|coins?|probability|chance|ways|date|day)\b")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a question of one of these kinds, or None when `text` is something else."""
    if re.fullmatch(r"\s*(?:what(?:'s| is)\s+)?\d{1,18}\s?!\s*(?:=|은|는)?\s*[?？]?\s*", text.lower()):  # "5!" is no exclamation
        text = re.search(r"\d+", text).group() + " 팩토리얼"  # type: ignore[union-attr]
    if len(text) > MAX_CHARS or not _MAY_BE.search(text.lower()):
        return None
    return _answer(text, lang, _READERS)
