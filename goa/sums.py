"""Sums of daily life said in one sentence: a basket of things, rent and bills over a year, meetings one after another, what
grew by how much, a video at 1.5x, a recipe for more people.

A sentence is read whole or not at all: whatever is left over once its amounts, counts and asking words are taken makes it
something else. Nothing is stored."""
from __future__ import annotations

import datetime
import math
import re
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

from . import arith, calculator, i18n
from .calculator import Answer
from .patterns import lazy

MAX_CHARS = 160
_NUM = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "석": 3, "네": 4, "넷": 4, "넉": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
        "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_N = r"(?:\d{1,6}(?:\.\d{1,3})?|하나|둘|셋|넷|한|두|세|네|석|넉|다섯|여섯|일곱|여덟|아홉|열)"
_N_EN = r"(?:\d{1,6}(?:\.\d{1,3})?|an?|one|two|three|four|five|six|seven|eight|nine|ten|twelve)"
_WON = rf"(?:{arith.AMOUNT}|(?:천|만|십만|백만|천만|억)(?=\s?원))\s?(?:원|달러|유로|엔)?"
_USD = r"[$₩€]?\d[\d,]{0,14}(?:\.\d{1,3})?(?: ?(?:won|dollars?|bucks|euros?|krw|usd))?"
_CNT = r"(?:개|잔|줄|장|권|병|마리|그릇|인분|봉지|봉|팩|박스|캔|켤레|벌|판|조각|세트|통|자루|접시|명|대|곳|편)"
_ASK = r"(?:은|는|이|가)?\s*(?:총|모두|전부|다 ?(?:해서|합쳐서?|하면)|합쳐서?|합계|결국)?\s*(?:얼마|몇 ?(?:원|시간|분|개|퍼센트|프로|%|개월|달|주|시)|금액)[가-힣 ]{0,14}"
_HOW_EN = r"(?:how (?:much|many|long)|what)[a-z' ]{0,50}"
_PC = r"\s?(?:%|퍼센트|프로|percent)"


def _k(text: str) -> Fraction:
    t = text.strip()
    return Fraction(_NUM[t]) if t in _NUM else Fraction(t.replace(",", ""))


def _amt(text: str) -> Fraction:
    t = re.sub(r"[$₩€\s]|원|달러|유로|엔|won|dollars?|bucks|euros?|krw|usd", "", text)
    return Fraction(arith.exact(arith.amount("1" + t if re.fullmatch(r"[천만십백억]+", t) else t)))


def _n(x: Fraction, places: int = 2) -> str:
    return i18n.number(int(x) if x.denominator == 1 else round(float(x), places))


def _unit(t: str) -> Tuple[str, str]:
    if re.search(r"원|₩|won|krw", t):
        return "원", " won"
    return ("달러", " dollars") if re.search(r"\$|달러|dollar|bucks|usd", t) else ("", "")


def _said(t: str, x: Fraction, how_ko: str, how_en: str) -> Answer:
    ko, en = _unit(t)
    return Answer(f"{_n(x)}{ko}입니다. {how_ko}", f"{_n(x)}{en}. {how_en}")


# --- a basket -----------------------------------------------------------------------------------------------------------------
_JOIN = r"(?:이?랑|하고|이고|그리고|와|과|에|을|를|,|\+|더하기)?"
_ITEM = lazy(rf"(?P<name>[가-힣][가-힣 ]{{0,12}}?)?\s*(?:(?:개당|하나에)\s*)?(?:(?P<p1>{_WON})(?!\d)\s*(?:짜리|씩)?\s*(?:를|을)?\s*(?P<k1>{_N})(?![\d,.%])\s?(?P<u1>{_CNT})?|(?P<k2>{_N})\s?{_CNT}(?:에|를|을)?\s*(?:(?:개당|하나에)\s*)?(?P<p2>{_WON})\s*(?P<each>씩|짜리)?)\s*(?:씩)?\s*{_JOIN}[\s,]*(?=\D|\d)")
_FEE = lazy(rf"(?:그리고|거기에|,|에|이고|고|\s)*(?P<what>배송비|배달비|배송료|포장비|택배비|봉투값|수수료|팁)\s*(?:는|은|가|이)?\s*(?P<fee>{_WON})\s*(?:이면|면|이고|추가(?:하면)?|더하면|까지)?[\s,]*")
_OFF = lazy(rf"(?:그리고|거기에|,|에서?|이고|\s)*(?:(?P<pc>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}\s*(?:할인|세일)|(?P<cut>{_WON})\s*(?:짜리)?\s*(?:쿠폰|할인))\s*(?:쿠폰)?\s*(?:을|를)?\s*(?:쓰면|받으면|되면|이면|하면|적용하면|받아서|받고|이고|해서|하고)?[\s,]*")
_BUY = lazy(r"(?:사면|사고|살 ?때|시키면|주문하면|구매하면|먹으면|마시면|산다면|하면|이면|면|사|샀어)\s*,?\s*")
_OVER = lazy(rf"(?:(?P<year>1년|일 ?년|한 ?해)|(?P<month>한 ?달|1개월|{_N}\s?달|{_N}\s?개월)|(?P<week>일주일|1주일|한 ?주)|(?P<days>\d{{1,3}})\s?일)\s*(?:동안|간)?\s*(?:이면|마시면|먹으면|하면|에|면)?\s*")
_SAFE_END = lazy(_ASK + r"$")
_BASKET_EN = lazy(rf"(?:and |, ?(?:and )?)?(?P<k>{_N_EN}) (?P<name>[a-z][a-z ]{{0,24}}?) (?:at|for) (?P<p>{_USD})(?: each| apiece| a piece)?")
_TRAIL_EN = lazy(rf"\s*(?:,|and|with|plus|minus|\s)*(?:(?P<pc>\d{{1,2}}(?:\.\d{{1,2}})?){_PC} (?:off|discount)|(?P<fee>{_USD}) (?:for )?(?:shipping|delivery|tip))")


def _bought(t: str) -> Optional[Answer]:
    """"아메리카노 4500원 3잔이랑 라떼 5000원 2잔 얼마야?", with a discount and a delivery fee when they are said."""
    daily = re.match(r"(?:하루에?|매일|날마다)\s*", t)
    left = t[daily.end():] if daily else t
    rows: List[Tuple[Fraction, Fraction]] = []
    while len(rows) < 8:
        m = _ITEM.match(left)
        if not m or not m.group("name") and not rows and not re.search(r"짜리|씩|개당|하나에", m.group(0)):
            break
        if re.search(r"예산|월급|매출|이자|원금|대출|합계|총액|세금|할인|배송|배달", m.group("name") or ""):
            return None
        if m.group("p2") and not m.group("each") and "개당" not in m.group(0) and "하나에" not in m.group(0) and _k(m.group("k2")) > 1:
            return None   # "커피 3잔 15000원": the price of one, or of the three?
        rows.append((_amt(m.group("p1") or m.group("p2")), _k(m.group("k1") or m.group("k2"))))
        left = left[m.end():]
    if not rows:
        return None
    goods = sum((p * k for p, k in rows), Fraction(0))
    fee, off, cut, days = Fraction(0), Fraction(0), Fraction(0), 1
    for _ in range(6):
        for pattern in (_BUY, _FEE, _OFF, _OVER):
            m = pattern.match(left)
            if not m or not m.group(0).strip():
                continue
            if pattern is _FEE:
                fee += _amt(m.group("fee"))
            elif pattern is _OFF:
                off, cut = off + Fraction(m.group("pc") or 0), cut + (_amt(m.group("cut")) if m.group("cut") else 0)
            elif pattern is _OVER:
                if not daily:
                    return None
                number = re.match(_N, m.group("month") or "")
                days = 365 if m.group("year") else 7 if m.group("week") else int(m.group("days")) if m.group("days") else 30 * int(_k(number.group(0)) if number else 1)
            left = left[m.end():]
            break
        else:
            break
    if not _SAFE_END.match(left) or len(rows) == 1 and not (fee or off or cut or daily) or bool(daily) != (days > 1):
        return None
    total = goods * (100 - off) / 100 - cut + fee
    if total < 0:
        return None
    sums = " + ".join(f"{_n(p)} × {_n(k)}" for p, k in rows)
    more = (f", {_n(off)}% 할인" if off else "") + (f", {_n(cut)} 할인" if cut else "") + (f", 추가 {_n(fee)}" if fee else "") + (f", {days}일" if daily else "")
    return _said(t, total * days, f"{sums}{more}로 계산했습니다.", f"That is {sums}.")


def _bought_en(t: str) -> Optional[Answer]:
    t = re.sub(r"^(?:how much (?:is|are|for|would)|what (?:do|does|is|are)|what['’]?s)(?: the (?:total|cost|price) (?:for|of))?\s+", "", t)
    rows, at = [], 0
    while True:
        m = _BASKET_EN.match(t, at)
        if not m:
            break
        rows.append((_amt(m.group("p")), _k(m.group("k"))))
        at = m.end()
        while t[at:at + 1] == " ":
            at += 1
    if not rows:
        return None
    off, fee = Fraction(0), Fraction(0)
    while True:
        m = _TRAIL_EN.match(t, at)
        if not m:
            break
        off, fee, at = off + Fraction(m.group("pc") or 0), fee + (_amt(m.group("fee")) if m.group("fee") else 0), m.end()
    if not re.fullmatch(rf"[\s,]*(?:{_HOW_EN}|cost|come to|altogether|in total|total)?\W*", t[at:]):
        return None
    total = sum((p * k for p, k in rows), Fraction(0)) * (100 - off) / 100 + fee
    sums = " + ".join(f"{_n(p)} × {_n(k)}" for p, k in rows)
    return _said(t, total, f"{sums}로 계산했습니다.", f"That is {sums}{f', {_n(off)}% off' if off else ''}{f', plus {_n(fee)}' if fee else ''}.")


# --- so much a month --------------------------------------------------------------------------------------------------------------
_BILLS = lazy(rf"^(?:매달|매월|한 ?달에?|월)?\s*(?P<body>(?:[가-힣]{{2,8}}(?:은|는|이|가)?\s*{_WON}\s*(?:에|이고|이랑|랑|하고|,|과|와|씩|\s)*){{2,6}})(?:이면|면|내면)?\s*(?:1년(?:에|이면|간)?|일 ?년(?:에|이면|간)?|한 ?해(?:에)?|연간)\s*{_ASK}$")
_BILLS_EN = lazy(rf"^(?:if )?(?P<body>(?:(?:and |, ?)?(?:my |the )?[a-z ]{{2,20}}? (?:is|are|costs?) {_USD}\s*){{2,6}})(?:a|per|each|every) month,? (?:how much|what)[a-z ]{{0,20}}? (?:a|per|in a|for a|each) year$")
_UNTIL_EN = lazy(rf"^(?:if i |i )?(?:save|put away|set aside) (?P<a>{_USD}) (?:a|per|each|every) (?P<u>month|week|day),? (?:how long|when)[a-z' ]{{0,40}}? (?P<goal>{_USD})$")
_UNTIL = lazy(rf"^(?:(?P<u>매달|매월|한 ?달에|매주|일주일에|매일|하루에)\s*(?P<a>{_WON})(?:씩)?\s*(?:모으면|저축하면|저금하면|넣으면)|(?P<a2>{_WON})씩\s*(?P<u2>매달|매월|매주|매일)\s*(?:모으면|저축하면|저금하면))\s*(?P<goal>{_WON})\s*(?:까지|모으는 ?데|모으려면|되려면|만드는 ?데|이 되는 ?데)?\s*(?:얼마나|몇 ?(?:개월|달|주|일))[가-힣 ]{{0,14}}$")


def _bills(t: str) -> Optional[Answer]:
    m = _BILLS.match(t) or _BILLS_EN.match(t)
    if not m:
        return None
    each = [_amt(x) for x in re.findall(_USD if t.isascii() else _WON, m.group("body"))]
    x = sum(each, Fraction(0))
    line = " + ".join(_n(e) for e in each)
    return _said(t, x * 12, f"한 달에 {line} = {_n(x)}씩 12개월입니다.", f"That is {line} = {_n(x)} a month, for 12 months.")


def _until(t: str) -> Optional[Answer]:
    m = _UNTIL.match(t) or _UNTIL_EN.match(t)
    if not m:
        return None
    g = m.groupdict()
    a, goal, u = _amt(g["a"] or g.get("a2")), _amt(g["goal"]), g["u"] or g.get("u2")
    k = math.ceil(goal / a)
    ko, en = ("주", "week") if re.search(r"주|week", u) else ("일", "day") if re.search(r"일|하루|day", u) and "일주일" not in u else ("개월", "month")
    return Answer(f"{k}{ko} 걸립니다. {k}{ko}이면 {_n(a * k)}{_unit(t)[0]}이 됩니다(이자 제외).", f"{k} {en}{'s' if k != 1 else ''}: by then you have {_n(a * k)}{_unit(t)[1]}, without interest.")


# --- time ---------------------------------------------------------------------------------------------------------------------
_LAST = r"(?:(?:\d{1,3}(?:\.\d{1,2})?\s?시간)(?:\s?(?:\d{1,3}\s?분|반))?|\d{1,4}\s?분)"
_LAST_EN = r"(?:\d{1,3}(?:\.\d{1,2})? ?(?:hours?|hrs?)(?: (?:and )?\d{1,3} ?(?:minutes?|mins?))?|\d{1,4}[ -]?(?:minutes?|mins?))"
_ROWS = lazy(rf"^(?P<d>{_LAST})\s*(?:짜리|씩|걸리는|하는)\s*(?P<what>[가-힣 ]{{0,12}}?)\s*(?P<k>{_N})\s?(?:개|번|건|회|편|과목|명|세트|판)\s*(?:를|을)?\s*(?:연속으로|이어서)?\s*(?:하면|이면|면|보면|들으면)?\s*(?:총|모두|전부|다 ?해서|합쳐서)?\s*(?:몇 ?(?:시간|분)|얼마나)[가-힣 ]{{0,12}}$")
_ROWS_EN = lazy(rf"^(?:how (?:long|many hours) (?:are|is|do|will|would) )?(?P<k>{_N_EN}) (?P<d>{_LAST_EN}) [a-z]+s?(?:[a-z ,]{{0,40}})$")
_AT = r"(?:(?:오전|오후|아침|저녁|밤|새벽)\s?)?\d{1,2}(?:\s?시(?:\s?(?:\d{1,2}\s?분|반))?|:\d{2})"
_ENDS = lazy(rf"^(?:(?!오전|오후|아침|저녁|밤|새벽)[가-힣 ]{{0,12}}?(?:이|가|을|를|은|는)?\s+)?(?P<s>{_AT})\s*(?:에|부터)?\s*(?:시작(?:해서|하고|하면|하는)?|출발(?:해서|하고|하면)?|들어가서)?\s*(?:[가-힣]{{1,8}}(?:이|가)?\s*)??(?P<d>{_LAST})\s*(?:동안\s*)?(?:짜리)?\s*(?:이면|면|하면|걸리면|진행하면|뒤에?|후에?)?\s*(?:몇 ?시|언제)[가-힣 ]{{0,14}}$")
_ENDS_EN = lazy(rf"^(?:if )?(?:an?|the|my|our)? ?[a-z ]{{0,24}}?(?:starts?|begins?|leaves?|starting|beginning) at (?P<s>\d{{1,2}}(?::\d{{2}})?(?: ?[ap]m)?)(?: and|,)? (?:(?:it )?(?:lasts?|takes?|runs?|goes on)(?: for)?|for) (?P<d>{_LAST_EN}),? (?:when|what time)[a-z ]{{0,30}}$")
_SHIFTS = lazy(rf"^(?:(?P<p>{_N})\s?(?:명|사람)(?:이서|이|은)?\s*)?(?:하루에?|매일)\s*(?P<h>{_N})\s?시간(?:씩)?\s*(?P<d>{_N})\s?일(?:간|동안)?\s*(?:일하|근무하|작업하|공부하|하)면\s*(?:총|모두|전부)?\s*(?:몇 ?시간|얼마나)[가-힣 ]{{0,12}}$")
_EARN_EN = lazy(rf"^(?:if )?(?:i|we) work (?P<h>{_N_EN}) hours (?:a|per|each|every) day (?:for )?(?P<d>{_N_EN}) days(?: a week)?(?:,? (?:at|for) (?P<r>{_USD}) (?:an|per|each) hour)?,? (?:how (?:much|many)|what)[a-z ]{{0,30}}$")
_EARN = lazy(rf"^시급(?:이)?\s*(?P<r>{_WON})(?:으로|에|이고|,)?\s*하루에?\s*(?P<h>{_N})\s?시간(?:씩)?\s*(?P<d>{_N})\s?일(?:간|동안)?\s*(?:일하|근무하|하)면\s*{_ASK}$")
_FAST = lazy(rf"^(?:(?P<x>\d(?:\.\d{{1,2}})?)\s?배속(?:으로)?\s*(?P<d>{_LAST})(?:짜리)?|(?P<d2>{_LAST})(?:짜리)?\s*[가-힣 ]{{0,10}}?(?:을|를)?\s*(?P<x2>\d(?:\.\d{{1,2}})?)\s?배속(?:으로)?)\s*[가-힣 ]{{0,12}}?\s*(?:보면|들으면|하면|이면|면)?\s*(?:몇 ?(?:분|시간)|얼마나)[가-힣 ]{{0,12}}$")
_FAST_EN = lazy(rf"^(?:how long (?:is|does|are|will|would) )?(?:an? )?(?P<d>{_LAST_EN})(?: [a-z]+)? (?:at|on|in) (?P<x>\d(?:\.\d{{1,2}})?) ?(?:x|times)(?: speed)?(?:,? ?(?:is |takes? )?(?:how long|what)[a-z ]{{0,20}}| take)?$")
_SHARE = lazy(rf"^(?P<d>{_LAST})의\s*(?P<p>\d{{1,3}}(?:\.\d{{1,2}})?){_PC}\s*(?:는|은|면|이면)?\s*(?:몇 ?(?:시간|분)|얼마)[가-힣 ]{{0,12}}$")
_SHARE_EN = lazy(rf"^(?:how (?:long|many (?:hours|minutes)) is|what(?: is|['’]s)) (?P<p>\d{{1,3}}(?:\.\d{{1,2}})?){_PC} of (?P<d>{_LAST_EN})$")
_WEEKS_EN = lazy(r"^how many (?P<u>weeks|days) (?:are there |are |is it )?(?:between|from) (?P<a>\d{4}-\d{1,2}-\d{1,2}) (?:and|to|until|till) (?P<b>\d{4}-\d{1,2}-\d{1,2})$")
_WEEKS = lazy(r"^(?P<a>\d{4}-\d{1,2}-\d{1,2})\s*(?:부터|에서)\s*(?P<b>\d{4}-\d{1,2}-\d{1,2})\s*(?:까지)?\s*(?:는|은)?\s*(?:총|모두)?\s*몇 ?(?P<u>주)[가-힣 ]{0,12}$")


_VALID = lazy(r"^(?:[가-힣 ]{2,16}(?:은|는|이|가)\s*)?(?P<from>오늘|내일|\d{4}-\d{1,2}-\d{1,2})\s*부터\s*(?P<k>\d{1,4})\s?(?P<u>일|주)(?:간|동안)?\s*(?:이면|인데|이야|이고)?[\s,.]*(?:언제|며칠|몇 ?월 ?며칠)(?: ?까지)?[가-힣 ]{0,8}$|^(?:[a-z ]{2,30} (?:is|are) )?(?:valid|good|open) for (?P<k2>\d{1,4}) (?P<u2>days|weeks) from (?P<from2>today|tomorrow),? (?:until |till )?when[a-z ]{0,24}$")


def _valid(t: str) -> Optional[Answer]:
    """"유효기간은 오늘부터 30일, 언제까지야?": the first day is not counted, as in a contract."""
    m = _VALID.match(t)
    if not m:
        return None
    start = m.group("from") or m.group("from2")
    today = datetime.date.today()
    day = today if start in ("오늘", "today") else today + datetime.timedelta(1) if start in ("내일", "tomorrow") else datetime.date(*map(int, start.split("-")))
    end = day + datetime.timedelta(int(m.group("k") or m.group("k2")) * (7 if (m.group("u") or m.group("u2")) in ("주", "weeks") else 1))
    return Answer(f"{end.isoformat()}까지입니다. 첫날은 빼고 세었습니다.", f"Until {end.isoformat()}, not counting the first day.")


def _minutes(text: str) -> Fraction:
    hours = re.search(r"(\d+(?:\.\d+)?)\s?(?:시간|hours?|hrs?)", text)
    mins = re.search(r"(\d+)[ -]?\s?(?:분|min)", text)
    return Fraction(hours.group(1)) * 60 * bool(hours) + (Fraction(mins.group(1)) if mins else 0) + (30 if re.search(r"시간\s?반", text) else 0) if hours else Fraction(mins.group(1)) if mins else Fraction(0)


def _length(m: Fraction) -> Tuple[str, str]:
    h, rest = divmod(m, 60)
    ko = " ".join(x for x in (f"{_n(h)}시간" if h else "", f"{_n(rest)}분" if rest else "") if x) or "0분"
    en = " ".join(x for x in (f"{_n(h)} hour{'s' if h != 1 else ''}" if h else "", f"{_n(rest)} minute{'s' if rest != 1 else ''}" if rest else "") if x) or "0 minutes"
    also = h and rest
    return ko + (f"({_n(m)}분)" if also else ""), en + (f" ({_n(m)} minutes)" if also else "")


def _lasts(t: str) -> Optional[Answer]:
    m = _ROWS.match(t) or (_ROWS_EN.match(t) if "how" in t else None)
    if m:
        ko, en = _length(_minutes(m.group("d")) * _k(m.group("k")))
        return Answer(f"모두 {ko}입니다.", f"{en} in all.".capitalize())
    m = _SHIFTS.match(t)
    if m:
        p, h, d = _k(m.group("p") or "1"), _k(m.group("h")), _k(m.group("d"))
        return Answer(f"모두 {_n(p * h * d)}시간입니다({f'{_n(p)}명 × ' if m.group('p') else ''}{_n(h)}시간 × {_n(d)}일).", f"{_n(p * h * d)} hours.")
    m = _EARN_EN.match(t) or _EARN.match(t)
    if m:
        hours = _k(m.group("h")) * _k(m.group("d"))
        if not m.group("r"):
            return Answer(f"모두 {_n(hours)}시간입니다.", f"{_n(hours)} hours.")
        return _said(t, hours * _amt(m.group("r")), f"{_n(hours)}시간 일한 세전 금액입니다.", f"That is {_n(hours)} hours, before taxes.")
    m = _FAST.match(t) or _FAST_EN.match(t)
    if m:
        g = m.groupdict()
        x = Fraction(g["x"] or g.get("x2"))
        ko, en = _length(_minutes(g["d"] or g.get("d2")) / x) if x else ("", "")
        return Answer(f"{ko} 걸립니다.", f"It takes {en}.") if x else None
    m = _SHARE.match(t) or _SHARE_EN.match(t)
    if m:
        ko, en = _length(_minutes(m.group("d")) * Fraction(m.group("p")) / 100)
        return Answer(f"{ko}입니다.", f"{en}.".capitalize())
    m = _WEEKS.match(t) or _WEEKS_EN.match(t)
    if m:
        a, b = (datetime.date(*map(int, m.group(x).split("-"))) for x in "ab")
        days = abs((b - a).days)
        if m.group("u") == "days":
            return Answer(f"{days}일입니다.", f"{days} days.")
        w, rest = divmod(days, 7)
        return Answer(f"{w}주{f' {rest}일' if rest else ''}입니다. 모두 {days}일입니다.", f"{w} weeks{f' and {rest} days' if rest else ''}, {days} days in all.")
    return None


def _ends(t: str) -> Optional[Answer]:
    m = _ENDS.match(t) or _ENDS_EN.match(t)
    if not m:
        return None
    s = m.group("s")
    at = re.search(r"(\d{1,2})(?::(\d{2})|\s?시(?:\s?(\d{1,2})\s?분|\s?(반))?)?", s)
    h, mi = int(at.group(1)), int(at.group(2) or at.group(3) or (30 if at.group(4) else 0))
    if h > 24 or mi > 59:
        return None
    half = "pm" if re.search(r"오후|저녁|밤|pm", s) else "am" if re.search(r"오전|아침|새벽|am", s) else ""
    if half and h <= 12:
        h = h % 12 + (12 if half == "pm" else 0)
    end = Fraction(h * 60 + mi) + _minutes(m.group("d"))
    day, end = divmod(int(end), 1440)
    eh, em = divmod(end, 60)
    later = Answer("다음 날 ", " the next day") if day else Answer("", "")
    if half:
        ko = f"{'오후' if eh >= 12 else '오전'} {(eh - 1) % 12 + 1}시" + (f" {em}분" if em else "")
        return Answer(f"{later.ko}{ko}에 끝납니다.", f"It ends at {(eh - 1) % 12 + 1}:{em:02d} {'pm' if eh >= 12 else 'am'}{later.en}.")
    return Answer(f"{later.ko}{eh}시{f' {em}분' if em else ''}에 끝납니다.", f"It ends at {eh}:{em:02d}{later.en}.")


# --- rates --------------------------------------------------------------------------------------------------------------------------
_BY = r"(?:얼마나|얼마|몇 ?(?:퍼센트|프로|%))"
_GREW = lazy(rf"^(?:[가-힣 ]{{0,12}}?(?:이|가|은|는)?\s*)?(?:작년|지난해|지난달|지난주|어제|저번달|전월|전년|상반기|1분기|전에는?|예전에?는?)(?:에|에는|은|는|엔)?\s*(?:[가-힣]{{1,8}}(?:이|가|은|는)?\s*)?(?P<a>{_WON})\s*(?:이고|이었고|였고|인데|이었는데|였는데|에서|,|\s)*(?:올해|금년|이번 ?달|이번 ?주|오늘|이달|당월|하반기|2분기|지금은?)(?:에|에는|은|는|엔)?\s*(?:[가-힣]{{1,8}}(?:이|가|은|는)?\s*)?(?P<b>{_WON})\s*(?:이면|면|이라면|이야|인데|으로|로)?[\s,.]*{_BY}\s*(?:이나\s*)?(?:오른|늘|올랐|올라|증가|상승|줄|내렸|내린|떨어|감소|하락|성장|변|차이)[가-힣 ]{{0,12}}$")
_WENT = lazy(rf"^(?:[가-힣 ]{{0,14}}?(?:이|가|은|는)?\s*)?(?P<a>{_WON})\s*(?:에서|이다가|이었다가)\s*(?P<b>{_WON})\s*(?:으로|로|이|가)\s*(?:줄|늘|오르|올랐|올라|내리|내렸|떨어졌|떨어지|감소했|증가했|바뀌|바뀌었|됐|되)[가-힣]{{0,5}}\s*,?\s*{_BY}\s*(?:이나\s*)?[가-힣 ]{{0,14}}$")
_WENT_EN = lazy(rf"^(?:if )?(?:my |our |the )?[a-z ]{{1,24}}? (?:went|goes|grew|rose|fell|dropped|changed|increased|decreased|was|moved)(?: up| down)? from (?P<a>{_USD}) to (?P<b>{_USD}),? (?:(?:by )?what|how (?:much|many))[a-z% ]{{0,50}}$")
_TWICE = lazy(rf"^(?P<a>{_WON})(?:의|에서|에|을|를|짜리를?)?\s*(?P<p>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}\s*(?:를|을|씩|할인을?)?\s*(?P<k>{_N})\s?(?:번|차례)\s*(?:연속(?:으로|해서)?|이어서|반복해서?)?\s*(?:할인(?:하|받으|되)?|깎으|세일하|빼|내리)(?:면)?\s*(?:얼마|몇)[가-힣 ]{{0,12}}$")
_THEN_EN = lazy(rf"^(?:what(?: is|['’]s)|how much is) (?P<p>\d{{1,2}}(?:\.\d{{1,2}})?){_PC} off (?:of )?(?P<a>{_USD})(?:,? and)? then (?:another |an extra |an additional )?(?P<q>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}(?: off| more)*$")
_CHANGE = lazy(rf"^(?P<a>{_WON})(?:으로|로|을 가지고|가지고|이면|에|면)\s*(?:[가-힣]{{1,8}}\s)?(?P<p>{_WON})\s*(?:짜리(?:를|을)?|하는)\s*[가-힣 ]{{0,10}}?\s*(?:몇|최대 ?몇)\s?(?:개|잔|장|권|병|줄)(?:를|을)?\s*(?:까지\s*)?(?:사고|살 ?수 ?있고|사면|살 ?수 ?있어|사)?[\s,]*(?:얼마(?:가|나)?\s*(?:남|거스름)[가-힣 ]{{0,10}}|거스름돈[가-힣 ]{{0,14}})?$")
_CHANGE_EN = lazy(rf"^how many (?:[a-z ]{{0,20}}? )?(?:at |for )?(?P<p>{_USD})(?: each)? (?:[a-z]+ )?can i (?:buy|get) (?:with|for) (?P<a>{_USD})[a-z, ]{{0,50}}$")


def _grew(t: str) -> Optional[Answer]:
    m = _GREW.match(t) or _WENT.match(t) or _WENT_EN.match(t)
    if not m:
        return None
    a, b = _amt(m.group("a")), _amt(m.group("b"))
    if not a:
        return None
    x, (ko, en) = b - a, _unit(t)
    pc = _n(abs(x) / a * 100)
    if not x:
        return Answer("그대로입니다. 변화율은 0%입니다.", "It did not change: 0%.")
    return Answer(f"{_n(abs(x))}{ko} {'늘어' if x > 0 else '줄어'} {pc}% {'증가' if x > 0 else '감소'}입니다.", f"{'Up' if x > 0 else 'Down'} {pc}%, by {_n(abs(x))}{en}.")


def _again(t: str) -> Optional[Answer]:
    m = _TWICE.match(t)
    if m:
        k = _k(m.group("k"))
        if k > 12:
            return None
        x, p = _amt(m.group("a")), Fraction(m.group("p"))
        for _ in range(int(k)):
            x = x * (100 - p) / 100
        return _said(t, x, f"{_n(p)}%를 {int(k)}번 이어서 깎은 값입니다.", "")
    m = _THEN_EN.match(t)
    return _said(t, _amt(m.group("a")) * (100 - Fraction(m.group("p"))) * (100 - Fraction(m.group("q"))) / 10000, "", f"The second cut is taken off the lower price, so it is not {_n(Fraction(m.group('p')) + Fraction(m.group('q')))}% off.") if m else None


def _afford(t: str) -> Optional[Answer]:
    m = _CHANGE.match(t) or _CHANGE_EN.match(t)
    if not m:
        return None
    a, p = _amt(m.group("a")), _amt(m.group("p"))
    if not p:
        return None
    k = a // p
    ko, en = _unit(t)
    return Answer(f"{k}개 살 수 있고 {_n(a - k * p)}{ko}이 남습니다.", f"{k}, with {_n(a - k * p)}{en} left.")


# --- shares and fractions -------------------------------------------------------------------------------------------------------------
_FR = r"(?:\d{1,4}분의 ?\d{1,4}|\d{1,4}/\d{1,4})"
_FRACTIONS = lazy(rf"^(?:what(?: is|['’]s) )?(?P<a>{_FR})\s*(?P<op>더하기|빼기|곱하기|나누기|\+|-|×|x|\*|÷|plus|minus|times|divided by)\s*(?P<b>{_FR})\s*(?:은|는|이면|면|하면)?\s*(?:얼마|몇|뭐)?[가-힣 ]{{0,8}}$")
_RECIPE = lazy(rf"^(?P<n>{_N})\s?(?:인분|명)(?:에|은|분에|이 먹을 때)?\s*[가-힣 ]{{1,12}}?\s*(?P<x>{_N})\s?(?P<u>개|g|그램|ml|컵|스푼|큰술|장|봉지|kg)(?:이|가)?\s*(?:필요하면|들어가면|들면|이면|면)\s*(?P<m>{_N})\s?(?:인분|명)(?:에는?|은|이면|분은?)?\s*(?:몇|얼마)[가-힣 ]{{0,12}}$")
_RECIPE_EN = lazy(rf"^(?:if )?(?:an? |the |my )?[a-z ]{{0,16}}?(?:needs?|takes?|uses?|calls for) (?P<x>{_N_EN})(?P<u> [a-z ]{{1,20}}?) for (?P<n>{_N_EN})(?: people| persons| servings)?,? how (?:many|much)[a-z ]{{0,20}}? for (?P<m>{_N_EN})(?: people| persons| servings)?$")
_SPLIT_EN = lazy(rf"^(?:please )?(?:split|divide|share) (?P<a>{_USD}) between (?P<x>[a-z]{{2,14}}) and (?P<y>[a-z]{{2,14}}),?(?: (?:and|where|so that|if|but))? (?P<w>[a-z]{{2,14}}) (?:pays?|gets?|takes?|has|receives?) (?P<k>twice|double|three times|\d times) (?:as much|more|the amount)?(?: as [a-z]+)?$")
_SPLIT = lazy(rf"^(?P<a>{_WON})(?:을|를)?\s*(?P<x>[가-힣]{{2,4}}?)(?:이?랑|하고|과|와)\s*(?P<y>[가-힣]{{2,4}}?)(?:이|가|에게|한테)?\s*(?:나눠|나누는데|나누면|나누고|나눌 ?건데)[가-힣 ]{{0,6}}[\s,]*(?P<w>[가-힣]{{2,4}}?)(?:이|가|은|는)?\s*(?P<k>두|세|\d)\s?배(?:로|를|만큼)?\s*(?:더\s*)?(?:내|내면|받|받으면|가져|부담)[가-힣 ]{{0,16}}$")


def _parts(t: str) -> Optional[Answer]:
    m = _FRACTIONS.match(t)
    if m:
        def read(x: str) -> Fraction:
            p, q = re.findall(r"\d+", x)
            return Fraction(int(q), int(p)) if "분의" in x else Fraction(int(p), int(q))
        a, b, op = read(m.group("a")), read(m.group("b")), m.group("op")
        x = a + b if op in ("더하기", "+", "plus") else a - b if op in ("빼기", "-", "minus") else a / b if op in ("나누기", "÷", "divided by") else a * b
        if x.denominator == 1:
            return Answer(f"{x}입니다.", f"{x}.")
        near = f"{float(x):.4f}".rstrip("0")
        return Answer(f"{x.numerator}/{x.denominator}입니다(약 {near}).", f"{x.numerator}/{x.denominator}, about {near}.")
    m = _RECIPE.match(t) or _RECIPE_EN.match(t)
    if m and _k(m.group("n")):
        x, u = _k(m.group("x")) * _k(m.group("m")) / _k(m.group("n")), m.group("u")
        return Answer(f"{_n(x)}{u.strip()}입니다.", f"{_n(x)}{u}.")
    m = _SPLIT_EN.match(t) or _SPLIT.match(t)
    if m and m.group("w") in (m.group("x"), m.group("y")):
        k = {"twice": 2, "double": 2, "두": 2, "세": 3}.get(m.group("k")) or (3 if m.group("k") == "three times" else int(re.sub(r"\D", "", m.group("k"))))
        a, who = _amt(m.group("a")), m.group("w")
        other = m.group("y") if who == m.group("x") else m.group("x")
        big, small = a * k / (k + 1), a / (k + 1)
        ko, en = _unit(t)
        places = 0 if ko == "원" else 2
        return Answer(f"{who} {_n(big, places)}{ko}, {other} {_n(small, places)}{ko}입니다.", f"{who.capitalize()} {_n(big)}{en}, {other.capitalize()} {_n(small)}{en}.")
    return None


_READERS = [_valid, _bought, _bought_en, _bills, _until, _lasts, _ends, _grew, _again, _afford, _parts]
_BARE = lazy(r"(?<![\d가-힣])(?<!\d )(?=(?:천|만|십만|백만|천만|억) ?원)")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a sum of these kinds, or None when `text` is something else."""
    return calculator.answer(_BARE.sub("1", text), lang, _READERS) if len(text) <= MAX_CHARS else None


__all__ = ["answer"]
