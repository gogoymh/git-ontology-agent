"""Sums of everyday life told as a short story in one sentence: what is left of a pay, who pays how much of a bill, when to
leave, how many tiles a wall takes, what a sale earns after its fees.

Like `everyday` and `daily`, it matches the whole sentence with every number it needs and stores nothing. Where a story can
be told in any order, `_told` takes the parts it knows and gives up when a number or a word it does not know is left. What was
assumed (a margin on the selling price, 2,080 working hours a year, interest once a year) is said in the answer."""
from __future__ import annotations

import calendar
import datetime
import math
from fractions import Fraction
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import calculator, clock, i18n, numerals
from .calculator import _A, _HEAD_EN, _W, MAX_CHARS, Answer, _amt, _full, _n, _re, _result, _won
from .everyday import _lasting, _pick, _seconds
from .instant import _day
from .patterns import lazy

HOURS_A_YEAR = 2080      # 52 weeks of 40 hours
_COUNT = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_K = r"(?:\d{1,6}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|하나|둘|셋|넷)"
_PEOPLE = rf"(?P<n>{_K})\s?(?:명|사람)?(?:이서|이|끼리|으로)?"
_P = r"\s?(?:%|퍼센트|프로|percent)"
_R = r"\d{1,3}(?:\.\d{1,4})?"
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,4})?|\d{1,12}(?:\.\d{1,4})?"
_HOW = r"\s*(?:은|는|이|가|을|를)?\s*(?:각각\s*|한 ?(?:명|사람)(?:당|에)?\s*|1인당\s*|각자\s*|월\s*|매달\s*|총\s*)?(?:얼마|몇 ?(?:원|만 ?원))(?:씩)?[가-힣 ]{0,10}"
_IF = r"(?:이면|면|이라면|일 ?때|인데|이고|고|,)?"
_FILL = r"(?:그럼|그러면|혹시|나는?|내가?|저는?|제가?|우리(?:가|는)?|지금|근데|아|음)?\s*"


def _k(word: str) -> int:
    return _COUNT[word] if word in _COUNT else int(word.replace(",", ""))


def _told(t: str, parts: Dict[str, str], fill: str) -> Optional[Dict[str, str]]:
    """The value of each part of a story, wherever it stands; None when one says something twice or something else is left."""
    got: Dict[str, str] = {}
    for name, pattern in parts.items():
        found = list(_re(pattern).finditer(t))
        if len(found) > 1:
            return None
        if found:
            m = found[0]
            got[name] = next((g for g in m.groups() if g), m.group())
            t = t[:m.start()] + " " + t[m.end():]
    left = _re(fill).sub(" ", t)
    return got if not _re(r"[^\W_]").search(left) else None


# --- rent and shares ------------------------------------------------------------------------------------------------------------
def _to_rent(t: str) -> Optional[Answer]:
    """A deposit turned into rent at a yearly conversion rate."""
    rate = rf"(?:전월세\s?|월세\s?)?(?:전환율|전환 ?이율)(?:은|이|을|를)?\s*(?:연\s*)?({_R}){_P}(?:로|이면|면|일 ?때|이고|이야|야)?"
    said = _re(rate).search(t)
    if not said or not _re(r"월세").search(t):
        return None
    r, rest = Fraction(said.group(1)), " ".join((t[:said.start()] + " " + t[said.end():]).split()).strip(" ,?")
    m = _full(rf"{_FILL}전세(?:금|가|보증금)?(?:이|가|은)?\s*(?P<a>{_A}){_W}(?:짜리)?(?:을|를|인데|이고)?\s*(?:보증금\s*(?P<b>{_A}){_W}(?:은|는|만|을|를)?\s*(?:남기고|두고|빼고|에)\s*)?(?:나머지(?:는|를)?\s*)?(?:반전세나\s*)?월세(?:로|는)?\s*(?:바꾸면|바꿀 ?때|전환하면|돌리면|하면)?,?\s*(?:월세(?:는|가)?\s*)?(?:월\s*)?(?:얼마|몇)?[가-힣 ]{{0,8}}", rest)
    if m:
        a, b = _amt(m.group("a")), _amt(m.group("b") or "0")
        if b >= a:
            return None
        return _result(t, (a - b) * r / 1200, f"({_n(a)} - {_n(b)}) × {_n(r)}% ÷ 12개월입니다." if b else f"{_n(a)} × {_n(r)}% ÷ 12개월이고, 보증금은 0으로 보았습니다.", f"{_n(a - b)} × {_n(r)}% ÷ 12.")
    m = _full(rf"{_FILL}보증금(?:이|은)?\s*(?P<a>{_A}){_W}(?:에|이고|,)?\s*월세(?:가|는)?\s*(?P<c>{_A}){_W}\s*(?:인데|이고|에서|짜리(?:인데|에서)?|,)?\s*보증금(?:을|만)?\s*(?P<b>{_A}){_W}(?:으로|로)?\s*(?:올리|내리|바꾸|늘리|줄이|낮추|높이|하)면,?\s*(?:월세(?:는|가)?\s*)?(?:월\s*)?(?:얼마|몇)?[가-힣 ]{{0,8}}", rest)
    if not m:
        return None
    a, b, c = (_amt(m.group(x)) for x in "abc")
    by = (b - a) * r / 1200
    if c - by < 0:
        return Answer(f"보증금 {_n(b)}이면 월세로 바꿀 금액보다 커서 월세가 0이 됩니다.", "The deposit covers all of the rent.")
    return _result(t, c - by, f"보증금 {_n(abs(b - a))} × {_n(r)}% ÷ 12 = {_n(abs(by))}만큼 월세가 {'줄어듭니다' if by > 0 else '늘어납니다'}.", f"The rent changes by {_n(abs(b - a))} × {_n(r)}% ÷ 12 = {_n(abs(by))}.")


def _bill(t: str) -> Optional[Answer]:
    """A bill shared by people of whom some pay a part, or an amount of their own."""
    what = r"(?:[가-힣]{1,8}\s*){0,3}?"
    head = rf"{_FILL}{what}(?P<a>{_A}){_W}(?:을|를|이|가|짜리(?:를)?)?\s*(?:나왔(?:는데|어|고)|나온 ?(?:걸|거)|인데|,)?\s*"
    m = _full(rf"{head}{_PEOPLE}\s*(?:나누|나눠|내|부담하|n분의 ?1)[가-힣]*,?\s*(?:그중\s*|근데\s*)?(?P<h>{_K})\s?(?:명|사람)(?:은|는|만)?\s*(?:절반|반)(?:만|씩)?(?:만)?\s*(?:내|부담|나눠)?[가-힣 ,]{{0,12}}(?:얼마)?[가-힣 ]{{0,8}}", t)
    if m:
        a, n, h = _amt(m.group("a")), _k(m.group("n")), _k(m.group("h"))
        if not 0 < h < n:
            return None
        one = a / (n - h + Fraction(h, 2))
        return Answer(f"{n - h}명은 {_n(_whole(one))}{_won(t)[0]}씩, 절반만 내는 {h}명은 {_n(_whole(one / 2))}{_won(t)[0]}씩입니다. {_n(a)}을 {_n(n - h + Fraction(h, 2))}명분으로 나눴습니다.",
                      f"{n - h} pay {_n(_whole(one))} each and {h} half of that, {_n(_whole(one / 2))}.")
    m = _full(rf"{head}{_PEOPLE}\s*중(?:에서?)?\s*(?P<h>{_K})\s?(?:명|사람)(?:은|는|이)?\s*(?P<b>{_A}){_W}씩(?:만)?\s*(?:내|부담)[가-힣]*[,.?]?\s*(?:그럼\s*)?나머지(?:는|가|은)?{_HOW}", t)
    if m:
        a, n, h, b = _amt(m.group("a")), _k(m.group("n")), _k(m.group("h")), _amt(m.group("b"))
        if not 0 < h < n or b * h > a:
            return None
        return _result(t, _whole((a - b * h) / (n - h)), f"{_n(a)}에서 {h}명 몫 {_n(b * h)}을 뺀 {_n(a - b * h)}을 {n - h}명이 나눕니다.", f"{_n(a - b * h)} shared by {n - h}.")
    m = _full(rf"{head}{_PEOPLE}\s*(?:똑같이\s*)?(?:나누면|나눠 ?내면|나눠서? ?내면|내면|n분의 ?1 ?하면|더치페이하면){_HOW}", t) if _re(r"명|사람|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열").search(t) else None
    if m:
        a, n = _amt(m.group("a")), _k(m.group("n"))
        return _result(t, _whole(a / n), f"{_n(a)} ÷ {n}명입니다." + ("" if (a / n).denominator == 1 else " 원 아래는 반올림했습니다."), f"{_n(a)} ÷ {n}.") if n > 1 else None
    m = _full(rf"{_FILL}(?P<x>[가-힣]{{1,6}}?)(?:이랑|랑|하고|과|와)\s*(?P<y>[가-힣]{{1,6}}?)(?:이랑|랑|이|가|의|은|는)?\s*(?:월급|소득|수입|연봉|급여)(?:이|은|는)?\s*(?:각각\s*)?(?P<b>{_A}){_W}\s*(?:,|이랑|하고|과|와)\s*(?P<c>{_A}){_W}(?:인데|이고|이면|일 ?때|,)\s*(?:[가-힣]{{1,8}}\s*){{0,2}}?(?P<a>{_A}){_W}(?:을|를)?\s*(?:소득|월급|수입|버는|급여)\s*비율(?:대로|로|에 ?맞춰)?\s*(?:나누면|나눠|내면|부담하면)[가-힣 ]{{0,16}}", t)
    if m:
        a, b, c = (_amt(m.group(x)) for x in "abc")
        x, y = ("나" if w in ("나", "저") else w for w in (m.group("x"), m.group("y")))
        first = _whole(a * b / (b + c))
        return Answer(f"{i18n.josa(x, '은/는')} {_n(first)}{_won(t)[0]}, {i18n.josa(y, '은/는')} {_n(a - first)}{_won(t)[0]}입니다. {_n(a)}을 {_n(b)} 대 {_n(c)}로 나눴습니다.", f"{_n(first)} and {_n(a - first)}, in the ratio {_n(b)} to {_n(c)}.")
    return None


def _whole(x: Fraction) -> Fraction:
    return Fraction(round(x))


def _tip(t: str) -> Optional[Answer]:
    m = _pick((rf"{_HEAD_EN}(?:an? |the )?(?P<p>{_R}){_P} tip (?:on|for) (?:a )?\$?(?P<a>{_A})(?: dollars?)?(?: (?:bill|dinner|lunch|meal|tab))?,? (?:split|shared|divided)(?: evenly)? (?:in |by |between |among |into )?(?P<n>\d{{1,3}})(?: (?:ways|people|of us|friends))?",
               rf"{_FILL}(?:[가-힣]{{1,6}}\s*){{0,2}}(?P<a>{_A}){_W}(?:에)?\s*팁\s*(?P<p>{_R}){_P}(?:를|을)?\s*(?:주고|더해서?|얹어서?|포함해서?|넣고)?,?\s*(?P<n>{_K})\s?(?:명|사람)?(?:이서|이)?\s*(?:나누면|나눠 ?내면|내면){_HOW}"), t)
    if not m:
        return None
    a, p, n = _amt(m.group("a")), Fraction(m.group("p")), _k(m.group("n"))
    if not n:
        return None
    tip, whole = a * p / 100, a * (100 + p) / 100
    coin = "$" if "$" in t or "dollar" in t or "달러" in t else ""
    each = lambda x: f"{coin}{_cents(x) if coin else _n(_whole(x))}"  # noqa: E731
    return Answer(f"팁을 넣어 한 명이 {each(whole / n)}씩입니다. 팁은 {each(tip)}, 모두 {each(whole)}이고 팁만 나누면 {each(tip / n)}씩입니다.",
                  f"The tip is {each(tip)}, so {each(whole)} in all: {each(whole / n)} each. The tip alone is {each(tip / n)} each.")


def _cents(x: Fraction) -> str:
    return f"{math.floor(x * 100 + Fraction(1, 2)) / 100:,.2f}"


# --- kitchen --------------------------------------------------------------------------------------------------------------------
_UNIT = r"(?:kg|g|mg|ml|l|그램|킬로그램|킬로|리터|컵|큰술|작은술|스푼|개|장|알|쪽|cups?|tbsp|tsp|grams?)"
_SCALE = {"kg": 1000, "킬로그램": 1000, "킬로": 1000, "l": 1000, "리터": 1000}


def _portions(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:레시피(?:가|는|에)?\s*)?(?P<n>{_K})\s?(?:인분|명분)(?:에|이|은|는|기준)?\s*(?P<w>[가-힣 ]{{0,12}}?)\s*(?P<a>{_NUM}){_UNIT.replace('(?:', '(?P<u>', 1)}(?:씩|인데|이고|이면|이 ?들어가는데|이 ?필요한데|를? ?넣는데|,)?\s*(?P<k>{_K})\s?(?:인분|명분)(?:은|이면|이라면|면|에는|으로 ?하면|만들면|을 ?만들려면)?(?:\s*(?:얼마|몇|{_UNIT}|나|필요)\s?(?:{_UNIT})?[가-힣 ]{{0,12}})?", t.replace("그램", "g"))
    if m:
        a, n, k = Fraction(m.group("a").replace(",", "")), _k(m.group("n")), _k(m.group("k"))
        what = " ".join(m.group("w").split())
        return Answer(f"{what + ' ' if what else ''}{_n(a * k / n)}{m.group('u')}입니다. {n}인분에 {_n(a)}{m.group('u')}이니 1인분은 {_n(a / n)}{m.group('u')}입니다.", f"{_n(a * k / n)}{m.group('u')}, at {_n(a / n)} a serving.") if n else None
    m = _full(rf"{_FILL}(?:1인분(?:에|이|은)?|한 ?(?:명|사람)(?:이|당|에)?|1인당)\s*(?:[가-힣]{{1,6}}\s*)?(?P<a>{_NUM})\s?(?P<u>kg|g|ml|l|그램|킬로|리터)(?:씩|인데|이고|이면|먹는데|,)*\s*(?:[가-힣]{{1,8}}(?:가|이|은|는)?\s*)?(?P<b>{_NUM})\s?(?P<v>kg|g|ml|l|그램|킬로|리터)(?:이|가)?\s*(?:이면|면|있으면|로는?|으로는?)?\s*몇 ?(?:명|인분|사람)[가-힣 ]{{0,14}}", t)
    if not m:
        return None
    a, b = (Fraction(m.group(x).replace(",", "")) * _SCALE.get(m.group(u), 1) for x, u in ("au", "bv"))
    if not a:
        return None
    k = b / a
    return Answer(f"{math.floor(k)}명이 먹을 수 있습니다. {_n(b)} ÷ {_n(a)} = {_n(k)}인분입니다." if k.denominator > 1 else f"{_n(k)}명입니다. {_n(b)} ÷ {_n(a)}입니다.", f"{math.floor(k)} people: {_n(b)} ÷ {_n(a)} = {_n(k)} servings.")


# --- the road, the clock and the calendar ------------------------------------------------------------------------------------------
_ONE_LASTING = r"(?:\d{1,3}(?:\.\d{1,2})?\s?시간(?:\s?반)?(?:\s?\d{1,2}\s?분)?|\d{1,4}\s?분)"


def _length(said: str) -> Fraction:
    half = _re(r"\s?반").search(said)
    return (_seconds(_re(r"\s?반").sub("", said)) or Fraction(0)) + (1800 if half else 0)


def _drive(t: str) -> Optional[Answer]:
    m = _pick((rf"{_FILL}(?:[가-힣]{{1,8}}에서\s*[가-힣]{{1,8}}까지\s*)?(?:거리(?:가|는)?\s*)?(?P<a>{_NUM})\s?(?P<u>km|킬로미터|킬로|키로)(?:를|을|인데|이고|이면|,)?\s*(?:평균\s*)?(?:시속|시간당)\s*(?P<v>{_NUM})\s?(?:km|킬로미터|킬로|키로)?(?:로|으로)?\s*(?:가면|달리면|운전하면|주행하면|이동하면|면|가는 ?데)?,?\s*(?:몇 ?시간|얼마나|시간(?:이|은)? ?얼마나)[가-힣 ]{{0,12}}",
               rf"(?:if (?:i|we|you) )?(?:drive|travel|go|ride|driving) (?P<a>{_NUM}) (?P<u>miles?|km|kilomet(?:er|re)s?) at (?:an average of )?(?P<v>{_NUM}) ?(?:mph|km/h|kph|kmh|miles (?:an|per) hour|km (?:an|per) hour)(?: on average)?,? how (?:long|many hours)[a-z ]{{0,30}}",
               rf"how long (?:does|will|would) it take to (?:drive|travel|go|ride) (?P<a>{_NUM}) (?P<u>miles?|km|kilomet(?:er|re)s?) at (?P<v>{_NUM}) ?(?:mph|km/h|kph|kmh|miles (?:an|per) hour|km (?:an|per) hour)"), t)
    if not m:
        return None
    a, v = (Fraction(m.group(x).replace(",", "")) for x in "av")
    ko, en = _lasting(a / v * 3600)
    return Answer(f"{ko} 걸립니다. 거리 {_n(a)} ÷ 시속 {_n(v)}이고 쉬는 시간과 정체는 넣지 않았습니다.", f"It takes {en}: {_n(a)} ÷ {_n(v)}, without stops or traffic.")


def _at(half: Optional[str], h: str, mi: Optional[str], half_past: Optional[str] = None) -> Optional[int]:
    hour, minute = int(h), int(mi or (30 if half_past else 0))
    if hour > 24 or minute > 59 or half and hour > 12 and half != "오전":
        return None
    if half in ("오후", "저녁", "pm") or half == "밤" and hour >= 6 or half == "낮" and hour < 6:
        hour = hour % 12 + 12
    elif half and hour == 12:
        hour = 0
    return hour % 24 * 60 + minute


def _said_at(minutes: int, half: bool) -> Tuple[str, str]:
    minutes %= 1440
    h, m = divmod(minutes, 60)
    ko = (("오전 " if h < 12 else "오후 ") + str((h - 1) % 12 + 1) if half else str(h)) + "시" + (f" {m}분" if m else "")
    return ko, f"{(h - 1) % 12 + 1}:{m:02d} {'am' if h < 12 else 'pm'}"


def _leave(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:(?:오늘|내일)\s*)?(?:(?P<h>오전|오후|아침|저녁|낮|밤|새벽)\s*)?(?P<a>\d{{1,2}})\s?시(?:\s?(?:(?P<m>\d{{1,2}})\s?분|(?P<half>반)))?(?:에|까지)?\s*(?:[가-힣]{{1,8}}\s*){{0,2}}?(?:인데|이고|있는데|가야 ?(?:하는데|해|돼)|도착해야 ?(?:하는데|해|돼)|이면|,)\s*(?:[가-힣]{{1,6}}(?:에|까지|이|은|는|으로|로)?\s*){{0,2}}?(?P<d>{_ONE_LASTING})(?:이|정도|쯤)?\s*(?:걸리면|걸려|걸리는데|걸린다면|이면|면)[,.]?\s*(?:몇 ?시(?:에|쯤|까지)?|언제(?:쯤)?)\s*(?:집에서\s*)?(?:나가|출발|나서|떠나)[가-힣 ]{{0,10}}", t)
    if not m:
        return None
    at = _at(m.group("h"), m.group("a"), m.group("m"), m.group("half"))
    if at is None:
        return None
    ko, en = _said_at(at - int(_length(m.group("d")) // 60), bool(m.group("h")))
    return Answer(f"{ko}에는 나가야 합니다. 여유 시간은 넣지 않았습니다.", f"Leave by {en}, with no time to spare.")


def _flight(t: str) -> Optional[Answer]:
    """When a flight lands in the time of the place it lands in."""
    if not _re(r"비행|flight|도착").search(t):
        return None
    day = _re(r"(?:(\d{4})\s?[-./년]\s?)?(\d{1,2})\s?월\s?(\d{1,2})\s?일(?:이야|야|에|이고|인데)?").search(t)
    rest = " ".join((t[:day.start()] + " " + t[day.end():]).split()) if day else t
    rest = _re(rf"((?:오전|오후|아침|저녁|낮|밤|새벽)?\s*\d{{1,2}}\s?시(?:\s?\d{{1,2}}\s?분)?에)\s+((?:{clock._WORDS})에서)").sub(r"\2 \1", rest)   # the place first
    long_, start = rf"(?:비행기(?:로|가|는)?|비행(?: ?시간)?(?:이|은)?)\s*(?P<d>{_ONE_LASTING})(?:이|을)?\s*(?:걸리고|걸리는데|타고|이고|인데|날아가고|,)?", rf"(?P<x>{clock._WORDS})(?:에서|시간)?\s*(?:(?P<h>오전|오후|아침|저녁|낮|밤|새벽)\s*)?(?P<a>\d{{1,2}})\s?시(?:\s?(?P<m>\d{{1,2}})\s?분)?에?\s*(?:출발(?:하면|해서|하고|하는데|이면|,)?)"
    end = rf"(?P<y>{clock._WORDS})(?:에)?\s*(?:시간으로\s*)?(?:도착(?:하는|은|시간은|하면)?)?\s*(?:현지\s*)?(?:시간|시각)?(?:으로|로|은|는|이)?\s*(?:현지\s*)?(?:몇 ?시(?:에)?|언제|시간|시각)?\s*(?:도착)?[가-힣 ]{{0,6}}"
    m = _full(rf"{_FILL}{long_}\s*{start}\s*{end}[?,. ]*", rest) or _full(rf"{_FILL}{start}\s*{long_}(?:\s*면)?\s*{end}[?,. ]*", rest)
    if not m or m.group("x") in clock._WIDE or m.group("y") in clock._WIDE:
        return None
    at = _at(m.group("h"), m.group("a"), m.group("m"))
    if at is None:
        return None
    today = datetime.date.today()
    when = datetime.date(int(day.group(1) or today.year), int(day.group(2)), int(day.group(3))) if day else today
    if day and not day.group(1) and when < today:
        when = when.replace(year=when.year + 1)
    a, b = (clock._PLACES[m.group(x)] for x in "xy")
    left = datetime.datetime(when.year, when.month, when.day, at // 60, at % 60, tzinfo=clock._zone_of(a[0]))
    lands = (left.astimezone(datetime.timezone.utc) + datetime.timedelta(seconds=int(_length(m.group("d"))))).astimezone(clock._zone_of(b[0]))
    ko, en = _said_at(lands.hour * 60 + lands.minute, True)
    off = (lands.date() - when).days
    word = "같은 날" if not off else "다음 날" if off == 1 else "전날" if off == -1 else f"{off}일 뒤"
    note = "" if day else " 날짜를 말하지 않아 오늘을 기준으로 했습니다. 서머타임에 따라 달라질 수 있습니다."
    return Answer(f"{b[1]} 현지 시각으로 {lands.month}월 {lands.day}일({word}) {ko}에 도착합니다.{note}", f"It lands at {en} on {lands.date().isoformat()} in {b[2]}.")


_NTH = {"첫": 1, "첫째": 1, "첫번째": 1, "첫 번째": 1, "둘째": 2, "두번째": 2, "두 번째": 2, "셋째": 3, "세번째": 3, "세 번째": 3, "넷째": 4, "네번째": 4, "네 번째": 4, "마지막": -1,
        "first": 1, "second": 2, "third": 3, "fourth": 4, "last": -1}
_WEEK_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = [m.lower() for m in ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")]


def _nth_weekday(t: str) -> Optional[Answer]:
    nth = "|".join(sorted(_NTH, key=len, reverse=True))
    m = _full(rf"{_FILL}(?:(?P<y>\d{{4}})\s?년\s*)?(?P<m>\d{{1,2}})\s?월(?:의)?\s*(?P<k>{nth})\s*(?:주\s*)?(?P<w>[월화수목금토일])요일(?:은|이|는)?\s*(?:언제|며칠|몇 ?일)[가-힣 ]{{0,6}}", t) \
        or _full(rf"(?:when is|what (?:date|day) is) the (?P<k>{nth}) (?P<w>{'|'.join(_WEEK_EN)}) (?:of|in) (?P<mon>{'|'.join(_MONTHS)}),?(?: (?P<y>\d{{4}}))?", t)
    if not m:
        return None
    g, today = m.groupdict(), datetime.date.today()
    month = int(g["m"]) if g.get("m") else _MONTHS.index(g["mon"]) + 1
    if not 1 <= month <= 12:
        return None
    year = int(g["y"]) if g["y"] else today.year + (month < today.month)
    if not 1 <= year <= 9999:
        return None
    week = "월화수목금토일".index(g["w"]) if g.get("m") else _WEEK_EN.index(g["w"])
    every = [datetime.date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1) if datetime.date(year, month, d).weekday() == week]
    k = _NTH[g["k"]]
    day = every[k if k < 0 else k - 1]
    return Answer(f"{day.year}년 {day.month}월 {day.day}일입니다.", f"{day.isoformat()}, a {_WEEK_EN[week].title()}.")


def _born(t: str) -> Optional[Answer]:
    date = r"(\d{4}\s?[-./년]\s?\d{1,2}\s?[-./월]\s?\d{1,2}일?)"
    m = _full(rf"{_FILL}(?:생일(?:이|은)?|생년월일(?:이|은)?)?\s*{date}(?:에)?\s*(?:생일?|태어났(?:는데|으면|어)|출생)?(?:인데|이면|이고|이야|,)?\s*(?:지금\s*|오늘\s*)?(?:나는\s*)?(?:만\s*(?:으로\s*)?)?(?:몇 ?살|나이)[가-힣 ]{{0,12}}", t)
    if m:
        day, today = _day(m.group(1)), datetime.date.today()
        if day > today:
            return None
        years = today.year - day.year - ((today.month, today.day) < (day.month, day.day))
        return Answer(f"만 {years}세입니다({today.isoformat()} 기준).", f"{years} years old on {today.isoformat()}.")
    m = _full(rf"(?:d ?- ?day|디데이)(?:가|는|이|은|까지)?\s*{date}(?:인데|까지|이면|이야|,)?\s*(?:까지\s*)?(?:며칠|몇 ?일|얼마나|d ?- ?몇)[가-힣 ]{{0,10}}", t)
    if not m:
        return None
    day, today = _day(m.group(1)), datetime.date.today()
    left = (day - today).days
    return Answer(f"{left:,}일 남았습니다(D-{left}). 오늘은 {today.isoformat()}입니다." if left > 0 else "오늘입니다." if not left else f"{-left:,}일 지났습니다(D+{-left}).", f"{left:,} days left." if left >= 0 else f"{-left:,} days ago.")


def _playing(t: str) -> Optional[Answer]:
    m = _pick((rf"{_FILL}(?P<d>{_ONE_LASTING})\s?(?:짜리|분량)?(?:의)?\s*(?:영상|강의|영화|동영상|인강|드라마|팟캐스트|오디오북)?(?:을|를|은|는)?\s*(?P<v>\d(?:\.\d{{1,2}})?)\s?(?:배속|배)(?:으로|로)?\s*(?:보면|들으면|재생하면|틀면|돌리면)[가-힣 ]{{0,16}}",
               rf"how long (?:is|does|will) (?:a |an )?(?P<e>\d{{1,3}}(?:\.\d)?)[- ]?(?P<u>hour|minute)s? (?:video|lecture|movie|podcast)(?: take)? at (?P<v>\d(?:\.\d{{1,2}})?)x(?: speed)?"), t)
    if not m or not Fraction(m.group("v")):
        return None
    g = m.groupdict()
    ko, en = _lasting((_length(g["d"]) if g.get("d") else Fraction(g["e"]) * (3600 if g["u"] == "hour" else 60)) / Fraction(m.group("v")))
    return Answer(f"{ko} 걸립니다.", f"{en[:1].upper() + en[1:]}.")


_BYTES = {"kb": 10 ** 3, "mb": 10 ** 6, "gb": 10 ** 9, "tb": 10 ** 12, "기가": 10 ** 9, "메가": 10 ** 6, "테라": 10 ** 12}


def _download(t: str) -> Optional[Answer]:
    speed = r"(?P<v>\d{1,6}(?:\.\d{1,3})?)\s?(?P<s>[kmg]bps|[kmg]b/s|[kmg]bit/s)"
    m = _pick((rf"{_FILL}(?P<a>\d{{1,6}}(?:\.\d{{1,3}})?)\s?(?P<u>[kmgt]b|기가|메가|테라)(?:짜리)?\s*(?:[가-힣]{{1,6}})?(?:을|를|이)?\s*{speed}(?:로|으로|의)?\s*(?:속도로?\s*)?(?:인터넷(?:으로|에서)?\s*)?(?:받으면|내려받으면|다운로드하면|다운받으면|전송하면|올리면|업로드하면|이면)[가-힣 ]{{0,16}}",
               rf"how long (?:does|will|would) it take to (?:download|upload|transfer|send) (?:a )?(?P<a>\d{{1,6}}(?:\.\d{{1,3}})?) ?(?P<u>[kmgt]b)(?: file)? (?:at|on|over|with) (?:a )?{speed}(?: connection)?"), t)
    if not m:
        return None
    v = Fraction(m.group("v")) * {"k": 10 ** 3, "m": 10 ** 6, "g": 10 ** 9}[m.group("s")[0]]
    in_bytes = m.group("s").endswith("b/s")   # MB/s counts bytes, Mbps bits
    if not v:
        return None
    ko, en = _lasting(Fraction(m.group("a")) * _BYTES[m.group("u")] * 8 / (v * (8 if in_bytes else 1)))
    note = "" if in_bytes else " 1바이트는 8비트이고, 속도가 그대로 나올 때의 값입니다."
    return Answer(f"{ko} 걸립니다.{note}", f"{en[:1].upper() + en[1:]}, if the line keeps that speed.")


# --- shares of a whole, marks --------------------------------------------------------------------------------------------------
def _part_of(t: str) -> Optional[Answer]:
    unit = r"(?:명|건|회|번|개|표|사람)"
    m = _full(rf"{_FILL}(?:[가-힣]{{1,8}}\s*){{0,2}}?(?P<a>{_NUM})\s?{unit}\s*(?:중(?:에서?)?|가운데)\s*(?:[가-힣]{{1,6}}\s*)?(?P<b>{_NUM})\s?{unit}(?:이|가|만)?\s*(?:[가-힣]{{1,8}}\s*){{1,2}}?,?\s*(?P<w>(?:[가-힣]{{1,4}} )?[가-힣]{{1,6}}(?:율|률)|비율|몇 ?(?:%|퍼센트|프로))(?:은|이|는|가)?\s*(?:얼마|몇 ?(?:%|퍼센트|프로)?)?[가-힣 ]{{0,8}}", t)
    if m:
        a, b = (Fraction(m.group(x).replace(",", "")) for x in "ab")
        name = m.group("w") if not m.group("w").startswith("몇") else "비율"
        return Answer(f"{i18n.josa(name, '은/는')} {_n(b / a * 100)}%입니다({_n(b)} ÷ {_n(a)}).", f"{_n(b / a * 100)}% ({_n(b)} ÷ {_n(a)}).") if a and b <= a else None
    m = _full(rf"{_FILL}(?:[가-힣]{{1,8}}(?:이|가|은|는)?\s*){{0,2}}?(?P<a>{_A})\s?(?:{unit}|원|만 ?원)?에서\s*(?P<b>{_A})\s?(?:{unit}|원|만 ?원)?(?:으로|로|이|가)?\s*(?:됐|되|늘|줄|올랐|오르|떨어|내렸|증가|감소|뛰)[가-힣]*,?\s*(?:몇|얼마나)\s?(?:%|퍼센트|프로)?(?:나|가)?\s*(?:늘|줄|증가|감소|오른|올랐|성장|떨어|내린|변|차이|이야|야)[가-힣 ]{{0,10}}", t)
    if not m:
        return None
    a, b = _amt(m.group("a")), _amt(m.group("b"))
    if not a:
        return None
    by = (b - a) / a * 100
    return Answer(f"{_n(abs(by))}% {'늘었습니다' if by >= 0 else '줄었습니다'}. {_n(a)}에서 {_n(b)}로 {_n(abs(b - a))} 차이입니다.", f"{'Up' if by >= 0 else 'Down'} {_n(abs(by))}%: from {_n(a)} to {_n(b)}.")


def _last_mark(t: str) -> Optional[Answer]:
    mark = r"\d{1,3}(?:\.\d)?"
    m = _pick((rf"{_FILL}(?:[가-힣]{{1,6}}\s*){{0,2}}?(?:점수|성적)?(?:가|는|이)?\s*(?P<rows>{mark}\s?점?(?:\s*(?:,|이랑|하고|과|와)\s*{mark}\s?점?){{1,9}})(?:이고|인데|이면|일 ?때|을 ?받았(?:는데|고|으면)|,)?\s*(?:마지막|다음|남은|이번|기말)\s*(?:시험|과목|점수)?(?:에서|은|는|에)?\s*(?:최소\s*)?몇 ?점(?:을|이상|은)?\s*(?:받아야|맞아야|나와야|이어야)\s*평균(?:이|은)?\s*(?P<want>{mark})\s?점?(?:이|을|은)?\s*[가-힣 ]{{0,8}}",
               rf"(?:my |i got |i have )?(?:test |exam )?(?:scores? )?(?:are |were |of )?(?P<rows>{mark}(?:(?:, and|,| and) {mark}){{1,9}})[,. ]+what (?:do i need|score do i need|must i get) (?:on|in) (?:the |my )?(?:last|next|final) (?:test|exam|one) (?:for|to get|to average) (?:an? )?(?:average (?:of )?)?(?P<want>{mark})(?: average| on average)?"), t)
    if not m:
        return None
    rows = [Fraction(x) for x in _re(mark).findall(m.group("rows"))]
    want = Fraction(m.group("want"))
    need = want * (len(rows) + 1) - sum(rows)
    over = " 100점 만점이면 이 평균에는 닿을 수 없습니다." if need > 100 and max([*rows, want]) <= 100 else ""
    return Answer(f"{_n(need)}점을 받아야 합니다. 시험 {len(rows) + 1}개의 평균이 {_n(want)}점이면 모두 {_n(want * (len(rows) + 1))}점이고, 지금까지 {_n(sum(rows))}점입니다.{over}",
                  f"{_n(need)}: {len(rows) + 1} tests averaging {_n(want)} make {_n(want * (len(rows) + 1))}, and you have {_n(sum(rows))}." + (" That is more than 100." if over else ""))


_POINTS = {"4.5": {"a+": "4.5", "a": "4", "a0": "4", "b+": "3.5", "b": "3", "b0": "3", "c+": "2.5", "c": "2", "c0": "2", "d+": "1.5", "d": "1", "d0": "1", "f": "0"},
           "4.3": {"a+": "4.3", "a": "4", "a0": "4", "a-": "3.7", "b+": "3.3", "b": "3", "b0": "3", "b-": "2.7", "c+": "2.3", "c": "2", "c0": "2", "c-": "1.7", "d+": "1.3", "d": "1", "d0": "1", "d-": "0.7", "f": "0"},
           "4.0": {"a+": "4", "a": "4", "a-": "3.7", "b+": "3.3", "b": "3", "b-": "2.7", "c+": "2.3", "c": "2", "c-": "1.7", "d+": "1.3", "d": "1", "f": "0"}}


def _grades(t: str) -> Optional[Answer]:
    top = _re(r"(4\.5|4\.3|4\.0)\s?(?:점\s?)?(?:만점|기준)(?:이면|으로|이고|에|이야)?").search(t)
    if not _re(r"학점").search(t) or not _re(r"평점|평균").search(t):
        return None
    rest = t[:top.start()] + " " + t[top.end():] if top else t
    row = r"(?:(\d)\s?학점(?:짜리)?(?:은|는|에|이)?\s*([a-df][+0-]?|a)|(?<![a-z])([a-df][+0-]?|a)(?:가|는|은|이)?\s*(\d)\s?학점)"
    found = _re(row).findall(rest)
    left = _re(r"학점|계산|평점|평균|이면|면|이고|이랑|하고|은|는|이|가|얼마|몇|점|야|돼|해|줘|내|일|때|이번|학기").sub(" ", _re(row).sub(" ", rest))
    if len(found) < 2 or _re(r"[^\W_]").search(left):
        return None
    scale = top.group(1) if top else "4.5"
    rows = [(Fraction(a or d), _POINTS[scale].get(b or c)) for a, b, c, d in found]
    whole = sum(w for w, _ in rows)
    if not whole or any(g is None for _, g in rows):
        return None
    mean = sum(w * Fraction(str(g)) for w, g in rows) / whole
    return Answer(f"평점은 {_n(mean)}입니다({_n(whole)}학점, {scale} 만점 기준).", f"The average is {_n(mean)} over {_n(whole)} credits, out of {scale}.")


# --- prices and sales --------------------------------------------------------------------------------------------------------------
def _price_for(t: str) -> Optional[Answer]:
    m = _pick((rf"{_FILL}(?:[가-힣]{{1,6}}\s*)?(?:원가|매입가|사입가)(?:가|는|이)?\s*(?P<c>{_A}){_W}(?:인데|이고|짜리(?:를)?|인 ?(?:물건|상품|제품)(?:을|를)?|에|이면|,)?\s*(?:마진|이익|이윤|수익)(?:율|률)?(?:을|를|이|은)?\s*(?P<p>{_R}){_P}(?:를|을|는|은|로|가)?\s*(?:남기|보|붙이|내|잡|하|가져가|되)[가-힣]*,?\s*(?:얼마(?:에|로|를)?|판매가(?:는|를)?(?: ?얼마(?:로|에)?)?|몇 ?원에)\s*(?:팔|받|판매|해야|책정|정|잡)?[가-힣 ]{{0,10}}",
               rf"(?:it |this |my product )?costs? (?:me )?\$?(?P<c>{_A}){_W},? (?:and )?(?:i want|what price gives|for) (?:a |an )?(?P<p>{_R}){_P} (?:profit |gross )?margin,? ?(?:what (?:should|do) i (?:charge|sell it for)|what price)?"), t)
    if not m:
        return None
    c, p = _amt(m.group("c")), Fraction(m.group("p"))
    if not 0 < p < 100:
        return None
    price = c / (1 - p / 100)
    up = Fraction(math.ceil(price)) if not _re(r"\$").search(t) else price
    return _result(t, up, f"판매가에서 {_n(p)}%({_n(up - c)})가 남는 값으로, 마진율은 판매가 기준입니다. 원가에 {_n(p)}%를 얹는 방식이면 {_n(c * (100 + p) / 100)}입니다.",
                   f"The margin is counted on the selling price: {_n(up - c)} of it is left. Adding {_n(p)}% to the cost instead gives {_n(c * (100 + p) / 100)}.")


def _sale(t: str) -> Optional[Answer]:
    """What one sale leaves after its cost, the fee of the market and the postage, told in any order."""
    if not _re(r"원가|매입가|사입가").search(t) or not _re(r"수수료|배송비|포장비").search(t):
        return None
    of = rf"({_A}){_W}"
    got = _told(t, {"fee": rf"(?:[가-힣]{{1,8}}\s*)?(?:판매\s?)?수수료(?:율)?(?:가|는|이|은)?\s*({_R}){_P}(?:이고|고|이면|면|에|인데|,)?", "cost": rf"(?:원가|매입가|사입가)(?:가|는|이|은)?\s*{of}(?:이고|이면|인데|면|에)?",
                    "post": rf"(?:배송비|택배비)(?:가|는|이|은)?\s*{of}(?:이고|이면|인데|면|에)?", "pack": rf"포장비(?:가|는|이|은)?\s*{of}(?:이고|이면|인데|면|에)?",
                    "price": rf"(?:판매가(?:가|는|이|은)?\s*)?{of}\s*(?:에|으로|로|짜리(?:를)?)?\s*(?:팔면|팔고|팔았을 ?때|팔 ?때|팔아서|팔아|판매하면|판매하고|판매|이면|인데|이고)?"},
                r"쿠팡|네이버|스마트스토어|마켓|에서|순이익|순수익|이익|수익|마진|얼마|나|남|아|는|은|이|가|야|지|돼|요|개당|하나|그럼|면|물건|상품|을|를|[?？,.]")
    if got is None or not {"price", "cost"} <= set(got):
        return None
    price, cost = _amt(got["price"]), _amt(got["cost"])
    fee = price * Fraction(got.get("fee", "0")) / 100
    more = sum((_amt(got[k]) for k in ("post", "pack") if k in got), Fraction(0))
    left = price - fee - cost - more
    how = " - ".join([_n(price), *([f"수수료 {_n(fee)}"] if fee else []), *([f"배송비 {_n(_amt(got['post']))}"] if "post" in got else []), *([f"포장비 {_n(_amt(got['pack']))}"] if "pack" in got else []), f"원가 {_n(cost)}"])
    return _result(t, left, f"{how}입니다." + (f" 판매가의 {_n(left / price * 100)}%입니다." if left > 0 else " 팔수록 손해입니다.") + " 부가세와 광고비는 넣지 않았습니다.", f"{_n(price)} less a fee of {_n(fee)}, {_n(more)} of postage and a cost of {_n(cost)}.")


def _instalment(t: str) -> Optional[Answer]:
    if "할부" not in t:
        return None
    got = _told(t, {"rate": rf"(?:연\s*|이자(?:율)?(?:는|은|가|이)?\s*|수수료(?:율)?(?:는|은|가|이)?\s*)+({_R}){_P}(?:이면|면|로|에|이고|인데)?", "months": r"(\d{1,2})\s?개월(?:로|에|,)?", "a": rf"({_A})\s?원?(?:을|를|짜리)?"},
                r"신용카드|카드로?|할부(?:로|를|이면|면)?|결제하면|사면|긁으면|매달|매월|한 ?달에|월|납입금|얼마(?:씩|야|나|예요)?|내야|내|해|돼|은|는|이|가|야|[?？,.]")
    if got is None or len(got) < 3:
        return None
    a, r, n = _amt(got["a"]), Fraction(got["rate"]) / 1200, int(got["months"])
    if not n or a < 1000:
        return None
    pay = Fraction(round(a / n)) if not r else Fraction(round(a * r / (1 - 1 / (1 + r) ** n)))
    return _result(t, pay, f"매달 같은 금액을 내는 방식(원리금균등)으로 {n}개월이면 모두 {_n(pay * n)}이고 이자는 {_n(pay * n - a)}입니다. 카드사 방식에 따라 조금 다를 수 있습니다.", f"In {n} equal payments, {_n(pay * n)} in all.")


def _deal(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:[가-힣]{{1,8}}\s*)?(?P<a>{_A}){_W}(?:짜리|인데|인 ?게)?(?:가|이)?\s*(?P<x>\d{{1,2}})\s?\+\s?(?P<y>\d{{1,2}})(?:\s?행사)?(?:이면|면|인데|일 ?때)?,?\s*(?:하나에|한 ?개에?|개당|하나당)\s*(?:얼마|몇 ?원)[가-힣 ]{{0,8}}", t)
    if m:
        a, x, y = _amt(m.group("a")), int(m.group("x")), int(m.group("y"))
        return _result(t, a * x / (x + y), f"{x}개 값 {_n(a * x)}으로 {x + y}개를 받습니다.", f"{x + y} for the price of {x}.") if x else None
    m = _full(rf"{_FILL}(?P<k>{_K})\s?개(?:를|을)?\s*(?:이상\s*)?(?:사면|구매하면|구매 ?시)\s*(?P<p>{_R}){_P}\s*(?:할인|세일)(?:이면|인데|이고|해 ?주는데|해 ?주면|된다면|,)?\s*(?:(?:하나|한 ?개|개당)(?:에)?\s*)?(?P<a>{_A}){_W}\s*(?:짜리|인 ?(?:걸|것|거))?(?:를|을)?\s*(?P<n>{_K})\s?개(?:면|는|를|을|이면)?\s*(?:사면\s*)?(?:얼마|몇 ?원)?[가-힣 ]{{0,8}}", t)
    if not m:
        return None
    a, n, k, p = _amt(m.group("a")), _k(m.group("n")), _k(m.group("k")), Fraction(m.group("p"))
    off = p if n >= k else Fraction(0)
    return _result(t, a * n * (100 - off) / 100, f"{_n(a)} × {n}개 = {_n(a * n)}에서 {_n(p)}%를 뺐습니다." if off else f"{k}개부터 할인이라 {n}개에는 할인이 없습니다.", f"{_n(a * n)} less {_n(off)}%.")


def _shares(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:[가-힣]{{1,8}}\s*)?(?:주식\s*)?(?P<n>{_NUM})\s?주(?:를|을)?\s*(?:주당\s*)?(?P<a>{_A}){_W}(?:에)?\s*(?:사서|매수해서|매수하고|사고)\s*(?:주당\s*)?(?P<b>{_A}){_W}(?:에)?\s*(?:팔면|매도하면|팔았으면|팔 ?때|되면)[,]?\s*(?:(?:수익률|수익|이익|얼마)[가-힣 ]{{0,14}})", t)
    if not m:
        return None
    n, a, b = Fraction(m.group("n").replace(",", "")), _amt(m.group("a")), _amt(m.group("b"))
    if not a:
        return None
    left = (b - a) * n
    return Answer(f"수익률은 {_n((b - a) / a * 100)}%이고 {'이익은' if left >= 0 else '손실은'} {_n(abs(left))}{_won(t)[0]}입니다. 수수료와 세금은 넣지 않았습니다.", f"{_n((b - a) / a * 100)}%, or {_n(left)}, before fees and tax.")


# --- money that is left, or adds up -------------------------------------------------------------------------------------------------

def _spent(t: str) -> Optional[Answer]:
    one = rf"[가-힣][가-힣 ]{{0,8}}?(?:에|이|가|은|는|로|으로)?\s*{_A}\s?원?"
    rows = rf"(?P<rows>{one}(?:\s*(?:,|이랑|하고|그리고|이고|고|\s)\s*{one}){{1,9}})"
    m = _full(rf"{_FILL}(?P<w>[가-힣]{{1,8}}?)(?:이|은|는)?\s*(?P<a>{_A}){_W}(?:에서|인데|이고|중에서?|으로|로|,)\s*{rows}\s*(?:을|를|씩)?\s*(?:쓰면|내면|나가면|빼면|넣으면|쓰고 ?나면|지출하면|빠지면),?\s*(?:얼마(?:나)?|몇 ?원)(?:이|가)?\s*(?:남|돼|되)[가-힣 ]{{0,8}}", t)
    if m:
        a, out = _amt(m.group("a")), [_amt(x) for x in _re(_A).findall(m.group("rows"))]
        left = a - sum(out)
        return _result(t, left, f"{_n(a)}에서 {' + '.join(_n(x) for x in out)} = {_n(sum(out))}을 뺐습니다." + (" 모자랍니다." if left < 0 else ""), f"{_n(a)} less {_n(sum(out))}.")
    m = _full(rf"{_FILL}{rows}(?:을|를|은|는)?\s*(?:다\s*|모두\s*|전부\s*)?(?:합치면|더하면|합하면|합쳐서|합계(?:는|가)?|합은)[가-힣 ]{{0,14}}", t)
    if not m or not _re(r"원|만|천").search(t):
        return None
    out = [_amt(x) for x in _re(_A).findall(m.group("rows"))]
    return _result(t, sum(out, Fraction(0)), f"{' + '.join(_n(x) for x in out)}입니다.", f"{' + '.join(_n(x) for x in out)}.")


def _hiring(t: str) -> Optional[Answer]:
    """What an employee costs the company: the pay and what the company adds of the social insurance."""
    if not _re(r"보험").search(t) or not _re(r"회사|직원|채용|뽑|고용|사장").search(t):
        return None
    got = _told(t, {"rate": rf"(?:4대\s?|사회\s?)?보험(?:료)?(?:\s*(?:회사\s?)?부담(?:분|률)?)?(?:이|은|는|가|을|를)?\s*({_R}){_P}(?:이면|로|이고|면|인데)?", "n": rf"(?:직원\s*)?({_K})\s?(?:명|사람)(?:을|를)?", "pay": rf"(?:월급|급여|기본급)(?:이|은|는|을|를)?\s*({_A}){_W}(?:이면|이고|인데|면|주고)?"},
                r"직원|회사(?:가|는|에서)?|총|모두|전부|얼마(?:나|를)?|뽑으면|채용하면|고용하면|고용할 ?때|쓰면|쓰는|써|내|들어|드는|부담해|비용|인건비|한 ?달에|매달|월|은|는|이|가|야|지|돼|요|[?？,.]")
    if got is None or not {"pay", "rate"} <= set(got):
        return None
    pay, rate, n = _amt(got["pay"]), Fraction(got["rate"]), _k(got.get("n", "1"))
    return _result(t, pay * n * (100 + rate) / 100, f"월급 {_n(pay * n)}에 회사가 내는 보험료 {_n(rate)}% {_n(pay * n * rate / 100)}을 더한 한 달 비용입니다. 퇴직금과 수당은 넣지 않았습니다.", f"{_n(pay * n)} of pay plus {_n(rate)}% of insurance, a month.")


def _remains(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:[가-힣]{{1,8}}(?:가|이|은|는)?\s*){{0,2}}?(?P<a>{_NUM})\s?(?P<u>일|개|시간|명|장|병|권|회|번|쪽|페이지|kg|g|km|l)\s*(?:중(?:에서?)?|에서|가운데)\s*(?:벌써\s*|이미\s*)?(?P<b>{_NUM})\s?(?P=u)(?:을|를|은)?\s*(?:썼|사용했|먹었|읽었|마셨|팔았|쓰|사용하|먹|읽|지났|보냈|갔)[가-힣]*,?\s*(?:이제\s*)?(?:며칠|몇 ?\S{{1,3}}|얼마나|얼마)(?:이|가)?\s*(?:더\s*)?남[가-힣 ]{{0,8}}", t)
    if not m:
        return None
    a, b = (Fraction(m.group(x).replace(",", "")) for x in "ab")
    return Answer(f"{_n(a - b)}{m.group('u')} 남았습니다.", f"{_n(a - b)} left.") if b <= a else None


# --- walls and floors --------------------------------------------------------------------------------------------------------------
def _tiles(t: str) -> Optional[Answer]:
    side = r"\d{1,4}(?:\.\d{1,3})?"
    m = _full(rf"{_FILL}(?:[가-힣]{{1,4}}(?:이|가|은)?\s*)?(?:가로\s*)?(?P<a>{side})\s?(?P<u>m|cm|미터)?\s*(?:x|×|\*|곱하기|,|에)\s*(?:세로\s*)?(?P<b>{side})\s?(?P<v>m|cm|미터)(?:인|짜리)?\s*(?:벽|바닥|방|면적|공간)?(?:에|이면|인데|에다)?\s*(?:[가-힣]{{1,8}}\s*)?(?P<x>{side})\s?(?:cm|센티|센치)?\s*(?:(?:x|×|\*)\s*(?P<y>{side})\s?)?(?:cm|센티미터|센티|센치)?(?:각)?\s*(?:짜리\s*)?(?:타일)?(?:을|를|로|이)?\s*(?:면|이면|붙이면|깔면|쓰면|붙이려면|깔려면)?,?\s*(?:타일(?:이|은)?\s*)?(?:몇 ?(?:장|개)|얼마나)[가-힣 ]{{0,10}}", t) if "타일" in t else None
    if not m:
        return None
    cm = lambda x, u: Fraction(x) * (1 if u == "cm" else 100)  # noqa: E731
    a, b = cm(m.group("a"), m.group("u") or m.group("v")), cm(m.group("b"), m.group("v"))
    x, y = Fraction(m.group("x")), Fraction(m.group("y") or m.group("x"))
    if not x or not y:
        return None
    n = math.ceil(a / x) * math.ceil(b / y)
    return Answer(f"{n:,}장입니다. 한 줄에 {math.ceil(a / x)}장씩 {math.ceil(b / y)}줄이고, 줄눈과 여유분은 넣지 않았습니다. 10% 여유를 두면 {math.ceil(n * 1.1 - 1e-9):,}장입니다.", f"{n:,} tiles, {math.ceil(a / x)} by {math.ceil(b / y)}, with none to spare.")


def _by_area(t: str) -> Optional[Answer]:
    m = _full(rf"{_FILL}(?:[가-힣]{{1,6}}\s*)?(?P<n>{_NUM})\s?(?P<u>평|㎡|m2|m²|제곱미터|헤베)(?:에|인데|짜리(?:에)?|을|를)?\s*(?:[가-힣]{{1,8}}\s*)?(?:평당|㎡당|m2당|1 ?평에|제곱미터당|헤베당)\s*(?P<a>{_A}){_W}(?:짜리|이면|면|인데|으로|에)*\s*(?:깔면\s*|하면\s*|시공하면\s*)?(?:총\s*)?(?:얼마|몇 ?원)[가-힣 ]{{0,8}}", t)
    if not m or (m.group("u") == "평") != bool(_re(r"평당|1 ?평에").search(t)):
        return None
    n, a = Fraction(m.group("n").replace(",", "")), _amt(m.group("a"))
    return _result(t, n * a, f"{_n(n)}{m.group('u')} × {_n(a)}입니다.", f"{_n(n)} × {_n(a)}.")


# --- in English --------------------------------------------------------------------------------------------------------------------
def _an_hour(t: str) -> Optional[Answer]:
    m = _full(rf"(?:i |we )?(?:earn|make|get paid|am paid|my salary is)\s+\$?(?P<a>{_A}){_W} (?:a|per|each) year[,.;]?(?: so)? ?(?:what(?:['’]s| is) (?:that|it)|how much is (?:that|it)|what does that come to) (?:per|an?|each|in an?) (?P<u>hour|week|month|day)", t.replace("?", "")) \
        or _full(rf"what is \$?(?P<a>{_A}){_W} (?:a|per) year (?:per|an?) (?P<u>hour|week|month|day)", t)
    if not m:
        return None
    a = _amt(m.group("a"))
    parts, how = {"hour": (HOURS_A_YEAR, "2,080 hours, 52 weeks of 40"), "week": (52, "52 weeks"), "month": (12, "12 months"), "day": (260, "260 days, 52 weeks of 5")}[m.group("u")]
    x = f"${_cents(a / parts)}" if "$" in t or "dollar" in t else _n(a / parts)
    return Answer(f"{x}입니다. 한 해를 {how.split(',')[0] if parts != HOURS_A_YEAR else '2,080시간(주 40시간 × 52주)'}으로 보았습니다.", f"{x} a{'n' if m.group('u') == 'hour' else ''} {m.group('u')} before tax, counting a year as {how}.")


def _height(t: str) -> Optional[Answer]:
    m = _full(r"(?:convert |what(?:['’]s| is) |how (?:tall|much|long) is )?(?P<f>\d{1,2})\s?(?:feet|foot|ft|['′])\s*(?:and )?(?:(?P<i>\d{1,2}(?:\.\d)?)\s?(?:inches|inch|in|[\"″])?)? (?:in|to|into) (?:cm|centimeters?|centimetres?|meters?|m)", t)
    if m:
        cm = Fraction(m.group("f")) * Fraction("30.48") + Fraction(m.group("i") or 0) * Fraction("2.54")
        return Answer(f"{_n(cm)}cm입니다.", f"{_n(cm)} cm, or {_n(cm / 100)} m.")
    m = _full(r"(?:convert |what(?:['’]s| is) |how (?:tall|much) is )?(?P<c>\d{2,3}(?:\.\d)?)\s?(?:cm|centimeters?|centimetres?) (?:in|to|into) (?:feet|ft|feet and inches|inches)", t)
    if not m:
        return None
    inches = Fraction(m.group("c")) / Fraction("2.54")
    return Answer(f"{int(inches // 12)}피트 {_n(round(float(inches % 12), 1))}인치입니다.", f"{int(inches // 12)} feet {_n(round(float(inches % 12), 1))} inches, or {_n(round(float(inches), 1))} inches.")


def _grown(t: str) -> Optional[Answer]:
    """An amount that grows by a rate each year, for some years."""
    years = r"(?P<n>\d{1,3})\s?"
    m = _pick((rf"(?:the |my |our )?(?:[a-z]{{1,12}} ){{1,2}}is \$?(?P<a>{_A}){_W},? (?:and |but )?(?:it )?(?:goes|going|grows|rises|increases) (?:up )?(?:by )?(?P<p>{_R}){_P} (?:a|per|each|every) year[,.;]? ?(?:what (?:is|will) (?:it|the [a-z]+)(?: be)?|how much (?:is|will) (?:it|the [a-z]+)(?: be)?) (?:in|after) {years}years?",
               rf"(?:if )?(?:i )?(?:invest|put|save|deposit|have)(?: in)? \$?(?P<a>{_A}){_W} (?:at|earning|with) (?P<p>{_R}){_P}(?: (?:interest|a year|per year|annually|annual interest))? (?:for|over) {years}years?[,.;]? ?(?:what (?:do|will|would) i (?:get|have|end up with)|how much (?:do|will|would) i (?:get|have)|what is it worth|how much is it worth|what does it grow to)[a-z ]{{0,16}}",
               rf"{_FILL}(?:[가-힣]{{1,8}}(?:가|이|은|는)?\s*)(?P<a>{_A}){_W}(?:인데|이고|에서|,)\s*(?:매년|해마다|1년에|연)\s*(?P<p>{_R}){_P}씩?\s*(?:오르면|인상되면|올리면|늘면|상승하면|커지면),?\s*{years}년\s?(?:뒤|후)(?:에는?|엔|이면)?{_HOW}"), t)
    if not m or int(m.group("n")) > 200:
        return None
    a, p, n = _amt(m.group("a")), Fraction(m.group("p")), int(m.group("n"))
    end = a * (1 + p / 100) ** n
    shown = f"{'$' if '$' in t else ''}{_cents(end)}"
    return Answer(f"{_n(_whole(end))}{_won(t)[0]}입니다. 해마다 {_n(p)}%씩 {n}번 붙인 값입니다.", f"{shown}: {_n(p)}% added once a year, {n} times. That is {_cents(end - a)} more.")


_READERS: List[Any] = [_to_rent, _bill, _tip, _portions, _drive, _leave, _flight, _nth_weekday, _born, _playing, _download, _part_of, _last_mark, _grades, _price_for, _sale, _instalment,
                       _deal, _shares, _spent, _hiring, _remains, _tiles, _by_area, _an_hour, _height, _grown]
# A word one of the readers needs: their patterns are compiled only for a sentence that has one.
_MAY_BE = lazy(r"월세|보험|몇 ?명|몇 ?사람|나누|나눠|나머지|비율|율은|률은|몇 ?%|몇 ?퍼|인분|시속|몇 ?시|도착|요일|몇 ?살|나이|d ?- ?day|디데이|배속|bps|b/s|평균|평점|원가|할부|\d ?\+ ?\d|할인이면|주를|합치면|더하면|합하면|합계|남|타일|평당|㎡당|팁|내면|절반|"
               r"늘|줄|뒤|후|\b(?:tip|per|an hour|feet|foot|ft|cm|drive|driving|travel|take|goes up|grows|rises|increases|invest|put|deposit|margin|need|when is)\b")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a sum of one of these kinds, or None when `text` is something else."""
    low = text.lower()
    if len(text) > MAX_CHARS or not _re(r"\d").search(low) or not _MAY_BE.search(low) or _re(r"[:：](?!\d)").search(low):
        return None
    said = _re(r"(?<=[^\d\s])[?？.!]\s+(?=\S)|(?<=\d)[?？!]\s+(?=\S)|(?<=\d)\.\s+(?=\S)").sub(", ", numerals.digits(_re(r"(?<![\d가-힣])(만|천)(?=\s?원)").sub(r"1\1", text)))
    return calculator.answer(said, lang, _READERS)


__all__: Sequence[str] = ["answer"]
