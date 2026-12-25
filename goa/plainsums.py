"""Sums said the way people say them, in one sentence, answered at once:

    모니터 3대 27만원씩 사고 키보드 3개 5만원씩 사면 얼마야?      1억을 30년 4.5%로 빌리면 월 상환액
    12개에 9800원이랑 20개에 15000원 중에 뭐가 싸?                Split $120 among 5 people with 20% tip

Like `goa.instant`: a reader matches the whole sentence with every number in it, nothing is stored, and what was assumed is
said. An amount keeps the currency it was given in; one without any is a bare number."""
from __future__ import annotations

import datetime
import math
import re
from decimal import ROUND_DOWN, Decimal, localcontext
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from . import arith, i18n, log, stages
from .patterns import lazy

_log = log.get("plainsums")

MAX = 200
Said = Tuple[str, str]     # in Korean, in English
_A = rf"[$₩€]?\s?(?:{arith.AMOUNT}|(?:천|만|십만|백만|천만|억)(?=\s?원))\s?(?:원|달러|유로|엔|won\b|dollars?\b)?"
_P = r"\d{1,4}(?:\.\d{1,4})?\s?(?:%|퍼센트|프로|percent)"
_K = r"\d{1,9}(?:,\d{3})*(?:\.\d{1,4})?"
_CNT = r"\s?(?:개|대|장|권|병|잔|벌|켤레|자루|통|팩|박스|봉지|마리|명|인분|롤|캔)"
_Q = r"\s*(?:총|모두|전부|다 ?해서|합쳐서?)?\s*(?:얼마|몇|뭐|금액|값|알려|계산)?[가-힣 ]{0,14}\W*$"
_WHO = r"[^\W\d_]{1,12}"
_SAFE = r"[^\d?!.]{0,16}?"


class Amount(NamedTuple):
    value: float
    unit: str       # "원", "$", "€", "엔" or ""

    def like(self, x: float) -> str:
        return money(x, self.unit)


def money(x: float, unit: str) -> str:
    if unit in ("$", "€"):
        return f"{unit}{x:,.2f}" if abs(x - round(x)) > 0.004 else f"{unit}{round(x):,}"
    x = round(x) if unit else round(x, 2)
    return i18n.number(int(x) if float(x).is_integer() else x) + unit


def amount(text: str) -> Amount:
    t = text.strip().lower()
    unit = "$" if "$" in t or "달러" in t or "dollar" in t else "€" if "€" in t or "유로" in t else "엔" if "엔" in t else "원" if re.search(r"원|won|₩", t) else ""
    t = re.sub(r"[$₩€]|원|달러|유로|엔|won|dollars?", "", t).strip()
    x = arith.amount("1" + t if re.fullmatch(r"[천만십백억]+", t) else t)
    return Amount(float(x), unit or ("원" if re.search(r"[천만억]$", t) else ""))


def _n(text: str) -> float:
    return float(re.sub(r"[^\d.]", "", text))


def _num(x: float, places: int = 2) -> str:
    x = round(x, places)
    return i18n.number(int(x) if float(x).is_integer() else x)


# --- buying -------------------------------------------------------------------------------------------------------------------
_BUY = lazy(rf"(?P<name>[^\W\d_][^\d,]{{0,20}}?)\s*(?P<q>{_K}){_CNT}(?:를|을)?\s*(?:개당\s*|하나에\s*)?(?P<p>{_A})(?:에|짜리)?\s*씩(?:에)?\s*(?:사고|하고|이랑|랑|그리고|이고|,|와|과|살|사면|사|구매\S*|주문\S*|하면|이면|면)*[\s,]*")
_BUY_EN = lazy(rf"(?:and |, ?)?(?P<q>{_K}) (?P<name>[a-z][a-z ]{{1,24}}?) (?:at|for) (?P<p>{_A}) (?:each|apiece)\s*")


def _bought(t: str) -> Optional[Said]:
    rows, at, pat = [], 0, _BUY if not t.isascii() else _BUY_EN
    body = re.sub(r"^(?:if i buy|how much (?:is|are|for)|what do|total for)\s+", "", t)
    while True:
        m = pat.match(body, at)
        if not m:
            break
        rows.append((m.group("name").strip(), _n(m.group("q")), amount(m.group("p"))))
        at = m.end()
    rest = body[at:].strip(" ?.!,")
    if len(rows) < 2 or not re.fullmatch(r"(?:총|모두|전부|다 ?해서|합쳐서)?\s*(?:얼마[가-힣 ]*|합계[가-힣 ]*|얼만지 알려줘)|(?:how much(?: is (?:it|that))?(?: in (?:all|total)| altogether)?|(?:cost|come to)(?: in total)?)?", rest) or len({p.unit for _, _, p in rows}) > 1:
        return None
    if not rest and "?" not in t:
        return None
    whole, unit = sum(q * p.value for _, q, p in rows), rows[0][2].unit
    parts = [f"{name} {_num(q)} × {money(p.value, unit)}" for name, q, p in rows]
    return f"모두 {money(whole, unit)}입니다({' + '.join(parts)}).", f"{money(whole, unit)} in all ({' + '.join(parts)})."


_SIZE = r"(?:k?g|mg|ml|l|oz|lbs?|리터|그램|개입?|장|매|롤|캔|병|봉지|팩|pack|pieces?|sheets?)"
_SIZES = {"kg": ("g", 1000.0), "l": ("ml", 1000.0), "리터": ("ml", 1000.0), "그램": ("g", 1.0), "lb": ("oz", 16.0), "lbs": ("oz", 16.0)}
_TWO = lazy(rf"(?:(?P<a>{_WHO})(?:는|은|:)\s*)?(?P<s1>{_K})\s?(?P<u1>{_SIZE})(?:에|짜리)?\s*(?P<p1>{_A})(?:이랑|랑|이고|하고|과|와|,)?\s*(?:(?P<b>{_WHO})(?:는|은|:)\s*)?(?P<s2>{_K})\s?(?P<u2>{_SIZE})(?:에|짜리)?\s*(?P<p2>{_A})(?:이면|면|인데|이야)?[\s,.]*(?:중에?서?|중)?\s*"
            r"(?:뭐가|어느 ?(?:게|것이|쪽이)|어떤 ?게|어디가|뭘 사는 ?게)\s*(?:더\s*)?(?:싸|싼|저렴|이득|이익|유리|나아|낫|좋)[가-힣 ]*\W*$")
_TWO_EN = lazy(rf"(?:which (?:one )?is (?:cheaper|a better deal|better value|the better buy)[:,]?\s*)(?P<s1>{_K})\s?(?P<u1>{_SIZE}) (?:for|at) (?P<p1>{_A}),? or (?P<s2>{_K})\s?(?P<u2>{_SIZE}) (?:for|at) (?P<p2>{_A})\W*$")


_BIG = ("kg", "l", "리터")


def _better_buy(t: str) -> Optional[Said]:
    m = _TWO.match(t) or _TWO_EN.match(t)
    if not m:
        return None
    g, rows = m.groupdict(), []
    for k, who in (("1", "a"), ("2", "b")):
        unit, times = _SIZES.get(g["u" + k], (g["u" + k], 1.0))
        p, s = amount(g["p" + k]), _n(g["s" + k]) * times
        if not s:
            return None
        rows.append((g.get(who) or f"{g['s' + k]}{' ' if t.isascii() else ''}{g['u' + k]}", p.value / s, p, unit))
    if rows[0][3] != rows[1][3] or rows[0][2].unit != rows[1][2].unit:
        return None
    unit, cur = rows[0][3], rows[0][2].unit
    shown = lambda x: f"{cur}{x:,.3f}" if cur in ("$", "€") else _num(x) + cur  # noqa: E731
    if abs(rows[0][1] - rows[1][1]) < 1e-9:
        return f"1{unit}당 {shown(rows[0][1])}으로 같습니다.", f"They cost the same: {shown(rows[0][1])} for 1 {unit}."
    if g["u1"] in _BIG and g["u2"] in _BIG:   # both said by the kilogram or the liter: the price of one of those
        unit, rows = g["u1"], [(name, x * _SIZES[g["u1"]][1], p, u) for name, x, p, u in rows]
    lo, hi = sorted(rows, key=lambda r: r[1])
    return (f"{lo[0]} 쪽이 더 쌉니다. 1{unit}당 값이 {lo[0]} {shown(lo[1])}, {hi[0]} {shown(hi[1])}입니다.",
            f"{lo[0]} is cheaper: {shown(lo[1])} for 1 {unit}, against {shown(hi[1])} for {hi[0]}.")


_COUPON = lazy(rf"(?:(?P<a1>{_A})\s*(?:짜리\s*)?(?:할인 ?)?쿠폰|쿠폰\s*(?P<a2>{_A})|(?P<a3>{_A})\s*할인)(?:이랑|랑|하고|과|와|,)\s*(?P<r>{_P})\s*(?:할인|쿠폰)*\s*(?:중에?서?|중)?[\s,]*(?P<p>{_A})(?:짜리)?(?:에는|에선|엔|에|는|이면|을 ?살 ?때|\s)*\s*(?:뭐가|어느 ?(?:게|쪽이)|뭘)\s*(?:더\s*)?(?:이득|싸|유리|나아|낫|좋|써)[가-힣 ]*\W*$")


_CUT = lazy(rf"(?P<p>{_A})\s*(?:짜리)?(?:를|을|에|에서|인데)?\s*(?P<r>{_P})\s*(?:짜리\s*)?(?:할인)?\s*쿠폰(?:을|으로)?\s*(?:쓰면|적용하면|사용하면|먹이면|있으면)?{_Q}")


def _coupon(t: str) -> Optional[Said]:
    one = _CUT.match(t)
    if one:
        whole, rate = amount(one.group("p")), _n(one.group("r"))
        return (f"{whole.like(whole.value * (1 - rate / 100))}입니다({whole.like(whole.value * rate / 100)} 할인).", "") if rate <= 100 else None
    m = _COUPON.match(t)
    if not m:
        return None
    off, rate, p = amount(next(g for g in m.group("a1", "a2", "a3") if g)), _n(m.group("r")), amount(m.group("p"))
    unit, by = p.unit or off.unit, p.value * rate / 100
    if by == off.value:
        return f"둘 다 {money(by, unit)} 할인이라 같습니다.", f"Both take {money(by, unit)} off."
    ko = f"{money(off.value, unit)} 쿠폰" if off.value > by else f"{_num(rate)}% 할인"
    en = f"{money(off.value, unit)} coupon" if off.value > by else f"{_num(rate)}% discount"
    return (f"{ko}이 {money(abs(off.value - by), unit)} 더 이득입니다. 쿠폰을 쓰면 {money(max(0, p.value - off.value), unit)}, {_num(rate)}% 할인을 받으면 {money(p.value - by, unit)}입니다.",
            f"The {en} saves {money(abs(off.value - by), unit)} more.")


_VAT = lazy(rf"(?P<p>{_A})(?:의|에|에서|은|는|짜리(?:의)?|에다)?\s*(?:부가세|부가가치세|vat)\s*(?:10%\s*)?(?:를|을)?\s*(?P<how>포함|더하|더한|합치|합친|붙이|붙인|제외|빼|뺀|별도)[가-힣]*\s*(?:금액|가격|값)?{_Q}")


def _vat(t: str) -> Optional[Said]:
    m = _VAT.match(t)
    if not m:
        return None
    p = amount(m.group("p"))
    if m.group("how") in ("제외", "빼", "뺀"):
        net = p.value / 1.1
        return f"부가세 10%를 빼면 {p.like(net)}입니다(부가세 {p.like(p.value - net)}).", f"{p.like(net)} without 10% VAT."
    return f"부가세 10%를 포함하면 {p.like(p.value * 1.1)}입니다(부가세 {p.like(p.value * 0.1)}).", f"{p.like(p.value * 1.1)} with 10% VAT."


# --- money over time ------------------------------------------------------------------------------------------------------------
def payment(p: float, rate: float, months: int) -> float:
    r = rate / 1200
    return p / months if not r else p * r / (1 - (1 + r) ** -months)


_TERM = r"(?P<y>\d{1,3})\s?(?P<yu>년|개월|years?|months?)(?:\s?(?:동안|간))?"
_LOAN = lazy(rf"(?P<p>{_A})(?:을|를)?\s*(?:(?:연 ?|금리 ?|이자 ?)*(?P<r1>{_P})(?:로|에|의)?[\s,]*{_TERM}|{_TERM.replace('?P<y>', '?P<y2>').replace('?P<yu>', '?P<yu2>')}[\s,]*(?:연 ?|금리 ?|이자 ?)*(?P<r2>{_P}))\s*(?:으로|로|에)?\s*(?:빌리면|대출\S*(?: 받으면)?|빌렸을 때|빌릴 때)[\s,]*(?:매달|한 ?달에|매월|월)\s*(?:상환액|납입액|얼마|이자|갚)[가-힣 ]*\W*$")
_LOAN_EN = lazy(rf"(?:if i )?borrow(?:ing)? (?P<p>{_A}) (?:at (?P<r1>{_P}) (?:for|over) {_TERM}|(?:for|over) {_TERM.replace('?P<y>', '?P<y2>').replace('?P<yu>', '?P<yu2>')} at (?P<r2>{_P}))[\s,.]*(?:what(?:['’]s| is) the |how much is the )?monthly payment\W*$")
_WAYS = lazy(rf"원리금 ?균등(?:이랑|랑|하고|과|와|,)\s*원금 ?균등\s*(?:상환)?(?:을|를)?\s*(?:비교\S*(?: ?줘)?|차이\S*)[\s,.:]*(?P<p>{_A})(?:을|를)?[\s,]*(?:연 ?|금리 ?)*(?P<r1>{_P})[\s,]*{_TERM}\W*$")


def _terms(g: Any) -> Tuple[Amount, float, int]:
    y, unit = g.get("y") or g.get("y2"), g.get("yu") or g.get("yu2")
    return amount(g["p"]), _n(g.get("r1") or g.get("r2")), int(y) * (12 if unit.startswith(("년", "year")) else 1)


def _loan(t: str) -> Optional[Said]:
    m = _LOAN.match(t) or _LOAN_EN.match(t)
    if not m:
        return None
    p, rate, months = _terms(m.groupdict())
    if not months or rate > 100:
        return None
    pay = payment(p.value, rate, months)
    return (f"매달 {p.like(pay)}씩 갚습니다. {months}개월 원리금균등 기준이고 총 이자는 {p.like(pay * months - p.value)}입니다.",
            f"{p.like(pay)} a month over {months} months with equal payments; {p.like(pay * months - p.value)} of interest in all.")


def _loan_ways(t: str) -> Optional[Said]:
    m = _WAYS.match(t)
    if not m:
        return None
    p, rate, months = _terms(m.groupdict())
    if not months or rate > 100:
        return None
    pay, part, r = payment(p.value, rate, months), p.value / months, rate / 1200
    a, b = pay * months - p.value, p.value * r * (months + 1) / 2
    return (f"원금균등의 총 이자가 {p.like(a - b)} 적습니다.\n- 원리금균등: 매달 {p.like(pay)}, 총 이자 {p.like(a)}\n- 원금균등: 첫 달 {p.like(part + p.value * r)}에서 마지막 달 {p.like(part + part * r)}까지 줄고, 총 이자 {p.like(b)}",
            f"Equal principal costs {p.like(a - b)} less interest.\n- Equal payments: {p.like(pay)} a month, {p.like(a)} of interest\n- Equal principal: from {p.like(part + p.value * r)} down to {p.like(part + part * r)}, {p.like(b)} of interest")


_SAVE = lazy(rf"(?:if i |when i )?(?:save|put away|invest|deposit)(?:ing)? (?P<p>{_A}) (?:a|per|every|each) month at (?P<r1>{_P})(?: interest)? for {_TERM}[\s,.]*(?:how much|what) (?:will|would|do) i (?:have|end up with|get)[a-z ]*\W*$")
_SAVE_KO = lazy(rf"(?:매달|매월|한 ?달에|월)\s*(?P<p>{_A})씩?\s*(?:연 ?|이율 ?|금리 ?|수익률 ?)*(?P<r1>{_P})(?:로|에|의)?\s*{_TERM}\s*(?:모으|저축하|적립하|투자하|넣으|굴리)\S*\s*얼마[가-힣 ]*\W*$")


def _saved(t: str) -> Optional[Said]:
    m = _SAVE.match(t) or _SAVE_KO.match(t)
    if not m:
        return None
    p, rate, months = _terms(m.groupdict())
    r = rate / 1200
    if months > 1200 or rate > 100:
        return None
    whole = p.value * months if not r else p.value * ((1 + r) ** months - 1) / r
    return (f"{p.like(whole)}이 됩니다. 매달 말에 넣고 월 복리로 계산했고, 넣은 돈은 {p.like(p.value * months)}, 이자는 {p.like(whole - p.value * months)}입니다(세금 제외).",
            f"{p.like(whole)}, put in at the end of each month with monthly compounding: {p.like(p.value * months)} saved and {p.like(whole - p.value * months)} of interest, before tax.")


_GROWS = lazy(rf"{_SAFE}(?:매년|해마다|연|1년에)\s*(?P<r>{_P})\s*(?:씩\s*)?(?P<d>늘|성장|오르|증가|커지|줄|감소|떨어)\S*\s*(?P<y>\d{{1,3}})\s?년\s*(?:뒤|후|지나면)?(?:에는|에|면|엔)?\s*(?:지금의\s*)?몇 ?배[가-힣 ]*\W*$")
_CAGR = lazy(rf"(?P<a>{_A})(?:이|가|에서)?\s*(?P<y>\d{{1,3}})\s?년\s?(?:만에|동안|간|뒤에?|후에?)?\s*(?P<b>{_A})(?:이|가|으로|로)?\s*(?:되면|됐으면|됐다면|늘면|오르면|불어나면|이면)[\s,]*(?:연평균|연간?|매년|cagr)\s*(?:수익률|성장률|이율|몇 ?%|증가율)?[가-힣 ]*\W*$")


def _grows(t: str) -> Optional[Said]:
    m = _GROWS.match(t)
    if m:
        r, y = _n(m.group("r")) * (-1 if m.group("d") in ("줄", "감소", "떨어") else 1), int(m.group("y"))
        if r <= -100 or y > 200 or r > 1000:
            return None
        x = (1 + r / 100) ** y
        return f"약 {_num(x)}배가 됩니다({_num(1 + r / 100, 4)}을 {y}번 곱한 값).", f"About {_num(x)} times ({_num(1 + r / 100, 4)} to the power {y})."
    m = _CAGR.match(t)
    if not m:
        return None
    a, b, y = amount(m.group("a")), amount(m.group("b")), int(m.group("y"))
    if not a.value or not y or not b.value:
        return None
    r = ((b.value / a.value) ** (1 / y) - 1) * 100
    return f"연평균 {_num(r)}%입니다({y}년 동안 {_num(b.value / a.value)}배, 복리 기준).", f"{_num(r)}% a year, compounded over {y} years."


_GROWTH = lazy(rf"(?:작년|지난 ?해|전년|지난 ?달|전월|지난 ?분기|어제)(?:의)?\s*{_SAFE}(?P<a>{_A})(?:이고|에서|인데|,|이었고|였고)?[\s,]*(?:올해|이번 ?달|이번 ?분기|금년|당월|오늘)(?:는|은|의)?\s*{_SAFE}(?P<b>{_A})(?:이면|면|인데|일 ?때|이야|야)?[\s,.]*(?:성장률|증가율|증감률|상승률|신장률|몇 ?%)[가-힣 %]*\W*$")
_MARGIN = lazy(rf"매출(?:이|은|액이?|액은?)?\s*(?P<a>{_A})(?:이고|에|,)?[\s,]*(?:비용|원가|지출)(?:이|은|가|는)?\s*(?P<b>{_A})(?:이면|면|일 ?때|인데|이야)?[\s,.]*(?:영업 ?)?(?:이익률|마진율?|이윤율)[가-힣 ]*\W*$")
_RATE = lazy(rf"(?:방문자?|노출|유입|조회)(?:수)?(?:가|이|는|은)?\s*(?P<a>{_K})\s?(?:명|회|건)?\s*(?:중에?서?|에|,)?\s*(?:구매자?\s*|가입\s*|클릭\s*)?(?P<b>{_K})\s?(?:명|건|회)(?:이|가)?\s*(?:구매|가입|결제|주문|클릭|신청|전환)?[가-힣]*[\s,.]*(?:구매 ?)?(?:전환율|구매율|가입률|클릭률)[가-힣 ]*\W*$")
_PRICED = lazy(rf"(?:원가|비용|매입가)(?:가|는|이|은)?\s*(?P<a>{_A})(?:에|인데|이고|,|짜리에)?\s*(?:마진(?:율)?|이익률?|이윤)(?:을|를|은|이)?\s*(?P<r>{_P})(?:를|을|로|으로)?\s*(?:붙이|남기|잡|보|하|넣)?\S*[\s,]*(?:판매가|정가|얼마에)[가-힣 ]*\W*$")


def _ratios(t: str) -> Optional[Said]:
    m = _GROWTH.match(t)
    if m:
        a, b = amount(m.group("a")), amount(m.group("b"))
        if not a.value:
            return None
        r = (b.value - a.value) / a.value * 100
        return f"{_num(r)}%입니다({a.like(a.value)} → {b.like(b.value)}).", f"{_num(r)}%."
    m = _MARGIN.match(t)
    if m:
        a, b = amount(m.group("a")), amount(m.group("b"))
        return (f"이익률은 {_num((a.value - b.value) / a.value * 100)}%입니다(이익 {a.like(a.value - b.value)} ÷ 매출 {a.like(a.value)}).", "") if a.value else None
    m = _RATE.match(t)
    if m:
        whole, part = _n(m.group("a")), _n(m.group("b"))
        return (f"{_num(part / whole * 100)}%입니다({_num(part)} ÷ {_num(whole)}).", "") if whole and part <= whole else None
    m = _PRICED.match(t)
    if m:
        a, r = amount(m.group("a")), _n(m.group("r"))
        if r >= 100:
            return None
        return (f"마진율을 판매가의 {_num(r)}%로 보면 판매가는 {a.like(a.value / (1 - r / 100))}입니다. 원가에 {_num(r)}%를 더하는 뜻이면 {a.like(a.value * (1 + r / 100))}입니다.", "")
    return None


_AIM = lazy(rf"(?:연|1년|올해|연간)\s*{_SAFE}(?:목표(?:가|는|액이?|를)?)?\s*(?P<a>{_A})(?:이면|면|일 ?때|인데|을 ?(?:하려면|팔려면|벌려면|달성하려면))[\s,]*(?:한 ?달에|매달|월|매월)\s*(?:평균\s*)?얼마(?:씩|나|를)?\s*(?:팔|벌|해|매출|달성)[가-힣 ]*\W*$")
_MEALS = lazy(rf"(?:직원|인원|팀원|사람|참석자|학생)?(?:이|은|수)?\s*(?P<k>\d{{1,6}})\s?명(?:이고|이|에|,)?[\s,]*(?:1 ?인당|한 ?명당|인당|한 ?사람당)?\s*(?:하루\s*)?(?P<what>[가-힣]{{1,6}}?)?(?:가|이|는|은)?\s*(?P<p>{_A})(?:씩|이고|,)?[\s,]*(?:한 ?달\s*|근무일\s*)?(?P<d>\d{{1,3}})\s?일(?:이면|면|이고|동안|치)?[\s,]*(?:한 ?달|총|전체|모두)?\s*(?P<what2>[가-힣]{{1,6}}?)?(?:는|은|이|가)?\s*(?:총\s*)?(?:얼마[가-힣 ]*)?\W*$")
_WAGE = lazy(rf"i (?:earn|make|get(?: paid)?) (?P<p>{_A}) (?:an|per) hour,?(?: and)?(?: i)?(?: work)? (?P<h>\d{{1,3}}(?:\.\d)?) hours (?:a|per) week[\s,.]*(?:how much|what)(?: is that| do i (?:earn|make))? (?:a|per) (?P<u>month|year)\W*$")
_TIP = lazy(rf"(?:split|divide) (?P<p>{_A}) (?:among|between|by) (?P<k>\d{{1,4}})(?: people| of us| friends| ways)?(?: (?:with|plus|including) (?:a )?(?P<r>{_P}) tip)?\W*$")
_TIP_KO = lazy(rf"팁(?:을|은)?\s*(?P<r>{_P})(?:를|을)?\s*(?:포함하면|더하면|내면|붙이면|포함해서)\s*(?P<p>{_A})(?:짜리)?\s*(?:식사|밥값|음식값|계산서|저녁|점심)?(?:는|은|이면|면)?{_Q}")


def _periods(t: str) -> Optional[Said]:
    m = _AIM.match(t)
    if m:
        a = amount(m.group("a"))
        return f"한 달에 {a.like(a.value / 12)}입니다({a.like(a.value)} ÷ 12).", ""
    m = _MEALS.match(t)
    if m and re.search(r"식대|식비|교통비|수당|비용|경비|일당|간식비|얼마", t):
        k, p, d = _n(m.group("k")), amount(m.group("p")), _n(m.group("d"))
        return f"{p.like(k * p.value * d)}입니다({_num(k)}명 × {p.like(p.value)} × {_num(d)}일).", ""
    m = _WAGE.match(t)
    if m:
        p, h = amount(m.group("p")), _n(m.group("h"))
        year = p.value * h * 52
        return "", (f"About {p.like(year / 12)} a month ({p.like(p.value)} × {_num(h)} hours × 52 weeks ÷ 12), before tax." if m.group("u") == "month" else f"{p.like(year)} a year ({p.like(p.value)} × {_num(h)} hours × 52 weeks), before tax.")
    m = _TIP.match(t)
    if m:
        p, k, r = amount(m.group("p")), int(m.group("k")), _n(m.group("r") or "0")
        whole = p.value * (1 + r / 100)
        return ("", f"{p.like(whole / k)} each" + (f": {p.like(whole)} with the tip, among {k}." if r else f", among {k}.")) if k else None
    m = _TIP_KO.match(t)
    if m:
        p, r = amount(m.group("p")), _n(m.group("r"))
        return f"{p.like(p.value * (1 + r / 100))}입니다(팁 {p.like(p.value * r / 100)}).", ""
    return None


_PAYER = lazy(rf"({_WHO}?)(?:가|이|은|는)?\s*({_A})[\s,]*(?:(?:이랑|하고|그리고)\s*)?")
_PAID = lazy(r"(?:을|를|씩)?\s*(?:냈|썼|결제했|부담했)\S*[\s,.]*(?:(?:둘이|셋이|넷이|다 ?같이|우리)\s*)?(?:서로\s*|어떻게\s*|얼마씩\s*)*(?:정산|더치|n빵|똑같이 나누)[가-힣 ]*\W*$")


def _settled(t: str) -> Optional[Said]:
    rows: List[Tuple[str, Amount]] = []
    at = 0
    while len(rows) < 9:   # one payer after another: a pattern that repeats them tries every way to cut a long message
        m = _PAYER.match(t, at)
        if not m:
            break
        rows.append((m.group(1), amount(m.group(2))))
        at = m.end()
    if not _PAID.match(t, at):
        return None
    if len(rows) < 2 or len({r[0] for r in rows}) != len(rows):
        return None
    share = sum(p.value for _, p in rows) / len(rows)
    left, out, unit = [[x, p.value - share] for x, p in rows], [], rows[0][1].unit
    while len(out) <= len(rows):
        lo, hi = min(left, key=lambda x: x[1]), max(left, key=lambda x: x[1])
        by = min(-lo[1], hi[1])
        if by < 0.5:
            break
        out.append(f"{i18n.josa(lo[0], '이/가')} {hi[0]}에게 {money(by, unit)}")
        lo[1] += by
        hi[1] -= by
    return (f"{', '.join(out)} 보내면 됩니다. 한 사람당 {money(share, unit)}씩 내는 셈입니다." if out else f"모두 {money(share, unit)}씩 내서 보낼 돈이 없습니다."), ""


# --- days and hours ----------------------------------------------------------------------------------------------------------------
_D = r"(?:(?P<y{0}>\d{{4}})\s?[-./년]\s?)?(?P<m{0}>\d{{1,2}})\s?(?:월|[-./])\s?(?P<d{0}>\d{{1,2}})\s?일?"
_BETWEEN = lazy(rf"{_D.format(1)}\s*(?:부터|에서|~)\s*{_D.format(2)}\s*(?:까지)?(?:는|은|면|이면)?\s*(?:총\s*)?(?:며칠|몇 ?일)[가-힣 ]*\W*$")
_BORN = lazy(rf"{_D.format(1)}\s?(?:생이면|생은|생인데|생|에 태어났으면|에 태어난 사람은)[\s,]*{_D.format(2)}(?:에|에는|이면|기준(?:으로)?)?[\s,]*(?:만\s*)?(?:몇 ?살|나이)[가-힣 ]*\W*$")
_WORKDAYS = lazy(rf"{_D.format(1)}\s*(?:부터|에서|기준(?:으로)?)?\s*(?:영업일|평일|근무일)(?:로|기준(?:으로)?|\s)*\s*(?P<k>\d{{1,4}})\s?일?\s*(?P<way>뒤|후|이후|전)[가-힣 ]*\W*$")
_ENDS = lazy(r"(?P<half>오전|오후|아침|저녁|밤)?\s*(?P<h>\d{1,2})\s?시(?:\s?(?:(?P<m>\d{1,2})\s?분|(?P<b>반)))?\s*(?:부터|에)\s*(?:시작(?:해서|하는|하면)?\s*)?(?:(?P<lh>\d{1,2})\s?시간)?\s*(?:(?P<lm>\d{1,3})\s?분)?\s*(?:짜리|씩)?\s*(?:회의|수업|강의|미팅|세션|상담|면접|경기|공연)(?:를|을|가|이)?\s*(?P<k>\d{1,2})\s?(?:개|번|건|교시|명|차례)(?:를|을)?\s*(?:이면|면|하면|연달아 하면|있으면)[\s,]*(?:몇 ?시|언제)[가-힣 ]*\W*$")
_ZONES = {"est": -5.0, "edt": -4.0, "cst": -6.0, "cdt": -5.0, "mst": -7.0, "mdt": -6.0, "pst": -8.0, "pdt": -7.0, "gmt": 0.0, "utc": 0.0, "bst": 1.0, "cet": 1.0, "cest": 2.0, "kst": 9.0, "jst": 9.0, "ist": 5.5, "sgt": 8.0, "aest": 10.0, "aedt": 11.0}
_CITIES = {"seoul": 9.0, "tokyo": 9.0, "beijing": 8.0, "shanghai": 8.0, "singapore": 8.0, "hong kong": 8.0, "taipei": 8.0, "bangkok": 7.0, "hanoi": 7.0, "jakarta": 7.0, "delhi": 5.5, "mumbai": 5.5, "dubai": 4.0, "korea": 9.0, "japan": 9.0,
           "서울": 9.0, "한국": 9.0, "도쿄": 9.0, "일본": 9.0, "싱가포르": 8.0, "베이징": 8.0, "홍콩": 8.0, "방콕": 7.0, "두바이": 4.0}
_ABROAD = lazy(rf"(?:what time is |when is )?(?P<h>\d{{1,2}})(?::(?P<m>\d{{2}}))?\s?(?P<ap>am|pm)?\s(?P<z>{'|'.join(_ZONES)})(?: time)? in (?P<c>[a-z ]+?)(?: time)?\W*$|(?P<z2>{'|'.join(_ZONES)})\s*(?:로|기준)?\s*(?P<half>오전|오후)?\s*(?P<h2>\d{{1,2}})\s?시(?:\s?(?P<m2>\d{{1,2}})\s?분)?(?:는|은|면|이면)?\s*(?P<c2>{'|'.join(c for c in _CITIES if not c.isascii())})\s*(?:시간)?(?:으로|에서|에선)?\s*몇 ?시[가-힣 ]*\W*$")


def _date(g: Any, k: int, year: int) -> datetime.date:
    return datetime.date(int(g[f"y{k}"] or year), int(g[f"m{k}"]), int(g[f"d{k}"]))


def _clock(x: float) -> Tuple[str, str]:
    x = round(x) % 1440
    h, m = divmod(x, 60)
    return (f"{'오전' if h < 12 else '오후'} {h % 12 or 12}시" + (f" {m}분" if m else ""), f"{h % 12 or 12}:{m:02d} {'am' if h < 12 else 'pm'}")


def _days(t: str) -> Optional[Said]:
    this = datetime.date.today().year
    m = _BETWEEN.match(t)
    if m:
        g = m.groupdict()
        a = _date(g, 1, this)
        b = _date(g, 2, a.year)
        if b < a and not g["y2"]:
            b = b.replace(year=a.year + 1)
        n = (b - a).days
        return (f"{n}일입니다. 첫날도 세면 {n + 1}일입니다({a} ~ {b}).", "") if n >= 0 else None
    m = _BORN.match(t)
    if m and m.group("y1"):
        a, b = _date(m.groupdict(), 1, this), _date(m.groupdict(), 2, this)
        return (f"만 {b.year - a.year - ((b.month, b.day) < (a.month, a.day))}세입니다({b} 기준).", "") if b >= a else None
    m = _WORKDAYS.match(t)
    if m:
        a, k = _date(m.groupdict(), 1, this), int(m.group("k"))
        if m.group("way") == "전":
            b, left = a, k
            while left:
                b -= datetime.timedelta(1)
                left -= b.weekday() < 5
        else:
            b = stages.go_on(a, k, True)
        return f"{b}({'월화수목금토일'[b.weekday()]})입니다. {a}은 세지 않았고 공휴일은 반영하지 않았습니다.", ""
    m = _ENDS.match(t)
    if m:
        g = m.groupdict()
        h, one = int(g["h"]), int(g["lh"] or 0) * 60 + int(g["lm"] or 0)
        if not one or h > 24:
            return None
        h += 12 if g["half"] in ("오후", "저녁", "밤") and h < 12 else 0
        at = h * 60 + (30 if g["b"] else int(g["m"] or 0)) + one * int(g["k"])
        return f"{_clock(at)[0]}에 끝납니다({one}분 × {g['k']}, 쉬는 시간 없이 이어진 경우).", ""
    m = _ABROAD.match(t)
    if m:
        g = m.groupdict()
        zone, city = g["z"] or g["z2"], (g["c"] or g["c2"]).strip()
        h, half = int(g["h"] or g["h2"]), g["ap"] or {"오전": "am", "오후": "pm"}.get(g["half"] or "", "")
        if city not in _CITIES or h > 24 or half and h > 12:
            return None
        h = h % 12 + (12 if half == "pm" else 0) if half else h
        at = h * 60 + int(g["m"] or g["m2"] or 0) + (_CITIES[city] - _ZONES[zone]) * 60
        day = math.floor(at / 1440)
        ko, en = _clock(at)
        return f"{ko}입니다{'(다음 날)' if day > 0 else '(전날)' if day < 0 else ''}.", f"{en} in {city.title()}{', the next day' if day > 0 else ', the day before' if day < 0 else ''}."
    return None


# --- measures and figures ---------------------------------------------------------------------------------------------------------
_PYEONG = lazy(rf"(?:평수\s*|면적\s*)?(?P<n>{_K})\s?평(?:이면|은|는|짜리(?:는|면)?)?\s*(?:몇\s*)?(?:제곱 ?미터|m2|m²|㎡)[가-힣 ]*\W*$")
_FEET = lazy(rf"(?P<f>\d{{1,2}})\s?(?:피트|ft|feet|foot|['′])\s*(?:(?P<i>\d{{1,2}}(?:\.\d)?)\s?(?:인치|in|inches|[\"″])?)?(?:는|은|이면|면)?\s*(?:몇\s*|in\s+|to\s+)?(?:cm|센티미터|센치|센티|centimeters?)[가-힣 ]*\W*$")
_ROOT = lazy(r"(?:루트|제곱근|√)\s*(?P<n>\d{1,9})(?:의 제곱근)?(?:를|을|은|는)?\s*소수점?\s*(?:아래\s*)?(?P<k>\d{1,2})\s?(?:자리|째 ?자리)[가-힣 ]*\W*$|(?:the )?square root of (?P<n2>\d{1,9}) to (?P<k2>\d{1,2}) (?:decimal places|decimals|digits)\W*$")
_V = r"(?P<{0}>\d{{1,6}}(?:\.\d{{1,3}})?)\s?(?P<{0}u>ml|밀리리터|밀리|l|리터|liters?|litres?|cc)"
_CUPS = lazy(rf"[가-힣]*\s*{_V.format('a')}(?:를|을|로|는)?\s*{_V.format('b')}(?:짜리)?\s*(?:컵|잔|병|통)?(?:에|으로|로)?\s*(?:따르|나눠 ?담|나누|담)\S*\s*몇\s?(?:잔|컵|병|통|개)[가-힣 ]*\W*$|how many {_V.format('b2')} (?:cups?|glasses|bottles) (?:fit in|are in|in|can i (?:fill|pour) (?:from|with)) {_V.format('a2')}\W*$")
_READ = lazy(rf"(?:하루에|매일|하루)\s*(?P<d>{_K})\s?(?:페이지|쪽|장)씩?\s*(?:읽으면|읽을 때|읽는다면)[\s,]*(?P<a>{_K})\s?(?:페이지|쪽|장)(?:짜리)?\s*(?:책|소설)?(?:은|는|을|를|이면)?\s*(?:다 ?읽는 ?데\s*)?(?:며칠|몇 ?일)[가-힣 ]*\W*$|if i read (?P<d2>{_K}) pages (?:a|per|every|each) day,? how (?:long|many days)(?: does| will| would| do)? (?:it take to (?:read|finish) )?(?:a |the )?(?P<a2>{_K})[ -]pages? book(?: take)?\W*$")
_GRADES = lazy(r"학점\s*(?:계산\s*)?[:：]?\s*(?P<rows>(?:[a-f][+0-]?\s*\d(?:\.\d)?\s?학점[\s,]*){2,12})(?:의\s*)?(?:평균|평점)[가-힣 ]*\W*$")
_GRADE = {"a+": 4.5, "a": 4.0, "a0": 4.0, "b+": 3.5, "b": 3.0, "b0": 3.0, "c+": 2.5, "c": 2.0, "c0": 2.0, "d+": 1.5, "d": 1.0, "d0": 1.0, "f": 0.0}
_LOTTO = lazy(r"(?:로또|lotto)\s*(?:(?:6/45|복권)\s*)?(?:1등\s*)?(?:에\s*)?(?:당첨\s*)?(?:될\s*)?확률[가-힣 ]*\W*$")


def _measures(t: str) -> Optional[Said]:
    m = _PYEONG.match(t)
    if m:
        return f"{_num(_n(m.group('n')) * 400 / 121)}㎡입니다(1평 = 약 3.3058㎡).", ""
    m = _FEET.match(t)
    if m:
        cm = _num(int(m.group("f")) * 30.48 + float(m.group("i") or 0) * 2.54)
        return f"{cm}cm입니다(1피트 = 30.48cm, 1인치 = 2.54cm).", f"{cm} cm."
    m = _ROOT.match(t)
    if m:
        n, k = int(m.group("n") or m.group("n2")), int(m.group("k") or m.group("k2"))
        if not 1 <= k <= 30:
            return None
        with localcontext() as c:
            c.prec = k + 20
            x = Decimal(n).sqrt().quantize(Decimal(1).scaleb(-k), rounding=ROUND_DOWN)
        return f"{x}입니다(소수점 아래 {k}자리까지, 그 아래는 버림).", f"{x}, cut after {k} decimals."
    m = _CUPS.match(t)
    if m:
        g = m.groupdict()
        size = lambda k: float(g[k] or g[k + "2"]) * (1000 if (g[k + "u"] or g[k + "2u"]).startswith(("l", "리터")) else 1)  # noqa: E731
        whole, one = size("a"), size("b")
        if not one:
            return None
        n, left = int(whole // one), whole % one
        return (f"{n}잔입니다." if not left else f"{n}잔을 채우고 {_num(left)}ml가 남습니다."), f"{n}" + ("." if not left else f", with {_num(left)} ml left.")
    m = _READ.match(t)
    if m:
        d, a = _n(m.group("d") or m.group("d2")), _n(m.group("a") or m.group("a2"))
        if not d:
            return None
        n = math.ceil(a / d)
        return f"{_num(n)}일 걸립니다({_num(a)} ÷ {_num(d)}).", f"{_num(n)} days ({_num(a)} ÷ {_num(d)})."
    m = _GRADES.match(t)
    if m:
        rows = [(_GRADE.get(x), float(w)) for x, w in re.findall(r"([a-f][+0-]?)\s*(\d(?:\.\d)?)\s?학점", m.group("rows"))]
        if any(x is None for x, _ in rows) or not sum(w for _, w in rows):
            return None
        whole = sum(w for _, w in rows)
        return f"평균 {_num(sum(x * w for x, w in rows if x is not None) / whole)}입니다({_num(whole)}학점, 4.5 만점 기준).", ""
    if _LOTTO.match(t):
        ways = math.factorial(45) // (math.factorial(6) * math.factorial(39))
        return f"{ways:,}분의 1입니다. 45개 번호 중 6개를 고르는 경우의 수입니다.", f"1 in {ways:,}."
    return None


_READERS: Tuple[Callable[[str], Optional[Said]], ...] = (_bought, _better_buy, _coupon, _vat, _loan, _loan_ways, _saved, _grows, _ratios, _periods, _settled, _days, _measures)
_MAY_BE = lazy(r"\d|[천만억] ?원|로또|lotto")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a sum of one of these kinds, or None when `text` is something else."""
    t = " ".join(text.lower().split())
    if len(t) > MAX or not _MAY_BE.search(t):
        return None
    ko = i18n.template_lang(lang) == "ko"
    for read in _READERS:
        try:
            got = read(t)
        except (arith.ParseError, ValueError, OverflowError, ZeroDivisionError):
            continue
        said = got and (got[0] if ko else got[1]) or got and (got[0] or got[1])
        if said:
            typed = {w.lower(): w for w in re.findall(r"[A-Za-z]+", text) if w != w.lower()}   # "B" is said as it was written
            said = re.sub(r"(?<![A-Za-z])[a-z]+(?![A-Za-z])", lambda m: typed.get(m.group(), m.group()) if not ko or len(m.group()) < 3 else m.group(), said) if ko else said
            _log.info("a sum in one sentence: %s", read.__name__.strip("_"))
            return said
    return None


__all__: List[str] = ["Amount", "amount", "answer", "money", "payment"]
