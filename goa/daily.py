"""Sums and choices of everyday life in one sentence, answered at once: which plan is cheaper over a year, which pack costs
less by the piece, what a habit costs in a month, when a book is finished.

Like `calculator`, whose helpers it uses: every reader matches the whole sentence with every number it needs, nothing is
stored, and what was assumed (a month of 30 days, 4.345 weeks) is said."""
from __future__ import annotations

import datetime
import re
from fractions import Fraction
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import i18n, numerals
from .calculator import MAX_CHARS, _A, _DAYS_EN, _DAYS_KO, _HEAD_EN, _TAIL_KO, _W, Answer, _amt, _full, _n, _re, _result, _won
from .calculator import answer as _answer
from .instant import _day
from .patterns import lazy

WEEKS = Fraction("4.345")     # weeks in a month
MONTH_DAYS = 30
_NAME = r"[가-힣a-z0-9][가-힣a-z0-9+ ]{0,14}?"
_SEP = r"\s*(?:,|\.|이고|고|인데|이며|;|/)?\s*(?:and |그리고 )?"
_WHICH = r"(?:뭐가|뭘|무엇이|어느 ?(?:게|것이|쪽이|거가|걸)|어떤 ?(?:게|것이|걸)|어디가|which(?: one| plan| pack)?(?: is)?)"
_CHEAP = r"(?:싸|싼|저렴|이득|이익|유리|나아|나은|낫|좋|절약|cheaper|better|the better deal|a better deal|less expensive|cheapest)"
_YEARS = {"년": 12, "해": 12, "year": 12, "years": 12, "개월": 1, "달": 1, "month": 1, "months": 1}
_COUNT = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "반": Fraction(1, 2), "a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def _name(x: str) -> str:
    """A name as it is shown: a letter alone was a capital before the sentence was made small."""
    x = re.sub(r"(?<![a-z])[a-z](?![a-z])", lambda m: m.group().upper(), x.strip())
    return x[:1].upper() + x[1:] if x.startswith("plan ") else x


def _many(text: str) -> Fraction:
    return Fraction(_COUNT[text]) if text in _COUNT else _amt(text)


# --- plans with a fee each month --------------------------------------------------------------------------------------------------
class _Plan(NamedTuple):
    name: str
    month: Fraction
    once: Fraction


_FEE = r"(?:가입비|초기 ?비용|설치비|등록비|입회비|기본 ?비용|선불)"
_NO_FEE = r"(?:없(?:음|고|이|어|다|는데|으며)?|무료|0원)"
_PLAN_KO = rf"(?P<name>{_NAME})(?:은|는|이|가)?\s*(?:월|매월|매달|(?:한|1) ?달에)\s*(?:요금\s*)?(?P<month>{_A}){_W}\s*(?:에|이고|고|,|\+)?\s*(?:{_FEE}(?:는|은|가|이)?\s*(?:(?P<once>{_A}){_W}|{_NO_FEE}))?(?:이고|고|이며|인데)?"
_PLAN_EN = rf"(?P<name>{_NAME}) (?:is|costs) [₩$]?(?P<month>{_A}){_W} (?:a|per|each|every) month(?:,? (?:plus|with|and) (?:(?:a |an )?(?:[₩$]?(?P<once>{_A}){_W})(?: ?(?:to join|to start|joining fee|sign-?up fee|setup fee|fee|upfront))?|(?:no|without a) (?:joining |sign-?up |setup )?fee))?"
_OVER = lazy(rf"(?P<n>{_A}|한|두|세)\s?(?P<u>년|개월|달|해)\s*(?:을|를|간|동안|정도)?\s*(?:이용|사용|쓰|유지|가입|다니|보)?(?:하면|면|으면|하는 ?경우|할 ?때|이면|기준(?:으로)?)?,?\s*{_WHICH}\s*(?:더|제일|가장)?\s*{_CHEAP}[가-힣 ]*"
             rf"|{_WHICH} {_CHEAP} (?:over|for|after|in) (?P<en>{_A}|a|one|two|three) (?P<eu>years?|months?)")
_FROM = lazy(rf"(?:몇|얼마나|언제)\s*(?:달|개월|년)?(?:째)?\s*(?:부터|이상|넘게|을 ?넘기면|써야|쓰면|은 ?써야)?\s*(?P<who>{_NAME})?(?:이|가|은|는)?\s*(?:더)?\s*{_CHEAP}[가-힣 ]*"
             rf"|(?:after how many months|from which month|when) (?:does|is|will) (?P<en>{_NAME}) (?:become |get |be )?{_CHEAP}")


def _plans(t: str) -> Optional[Answer]:
    ko = bool(_re(r"[가-힣]").search(t))
    found: List[_Plan] = []
    at = 0
    one = _re(_SEP + (_PLAN_KO if ko else _PLAN_EN) + _SEP)
    while len(found) < 6:
        m = one.match(t, at)
        if not m or m.end() == at:
            break
        found.append(_Plan(_name(m.group("name")), _amt(m.group("month")), _amt(m.group("once")) if m.group("once") else Fraction(0)))
        at = m.end()
    rest = t[at:].strip(" ,.")
    if len(found) < 2 or not rest or len({p.name for p in found}) < len(found):
        return None
    won, won_en = _won(t)
    m = _OVER.fullmatch(rest)
    if m:
        months = _many(m.group("n") or m.group("en")) * _YEARS[m.group("u") or m.group("eu")]
        costs = sorted(((p.once + p.month * months, p) for p in found), key=lambda x: x[0])
        rows_ko = ", ".join(f"{i18n.josa(p.name, '은/는')} {_n(c)}{won}" for c, p in costs)
        rows_en = ", ".join(f"{p.name} costs {_n(c)}{won_en}" for c, p in costs)
        how = _n(months)
        if costs[0][0] == costs[1][0]:
            return Answer(f"{how}개월이면 {i18n.josa(costs[0][1].name, '과/와')} {costs[1][1].name}의 비용이 같습니다. {rows_ko}입니다.", f"Over {how} months {costs[0][1].name} and {costs[1][1].name} cost the same: {rows_en}.")
        gap = costs[1][0] - costs[0][0]
        return Answer(f"{i18n.josa(costs[0][1].name, '이/가')} {_n(gap)}{won} 쌉니다. {how}개월 동안 {rows_ko}입니다.", f"{costs[0][1].name} is cheaper by {_n(gap)}{won_en}. Over {how} months {rows_en}.")
    m = _FROM.fullmatch(rest)
    if not m or len(found) != 2:
        return None
    who = _name(m.group("who") or m.group("en") or "").strip()
    a, b = found if not who or found[0].name.startswith(who) or who.startswith(found[0].name) else found[::-1]
    if who and not (a.name.startswith(who) or who.startswith(a.name)):
        return None
    if a.month > b.month and not who:
        a, b = b, a
    if a.month == b.month or (a.once - b.once) * (a.month - b.month) > 0:
        low = a if (a.once + a.month) <= (b.once + b.month) else b
        return Answer(f"기간과 상관없이 {i18n.josa(low.name, '이/가')} 쌉니다.", f"{low.name} is cheaper however long you use it.")
    even = (a.once - b.once) / (b.month - a.month)    # months after which both have cost the same
    whole = even.numerator // even.denominator
    same = a.once + a.month * even
    if a.month < b.month:
        tie = f"{_n(even)}개월이면 둘 다 {_n(same)}{won}으로 같습니다." if even.denominator == 1 else f"{whole}개월까지는 {i18n.josa(b.name, '이/가')} 쌉니다."
        tie_en = f"At {_n(even)} months both cost {_n(same)}{won_en}." if even.denominator == 1 else f"Up to {whole} months {b.name} is cheaper."
        return Answer(f"{whole + 1}개월부터 {i18n.josa(a.name, '이/가')} 유리합니다. {tie}", f"{a.name} is cheaper from month {whole + 1}. {tie_en}")
    last = whole - 1 if even.denominator == 1 else whole
    return Answer(f"{last}개월까지만 {i18n.josa(a.name, '이/가')} 유리합니다. {_n(even)}개월이 지나면 {i18n.josa(b.name, '이/가')} 쌉니다.", f"{a.name} is cheaper only up to month {last}; after {_n(even)} months {b.name} is.")


# --- packs ------------------------------------------------------------------------------------------------------------------------
_SIZES: Dict[str, Tuple[str, Fraction]] = {
    "ml": ("ml", Fraction(1)), "밀리리터": ("ml", Fraction(1)), "l": ("ml", Fraction(1000)), "리터": ("ml", Fraction(1000)), "g": ("g", Fraction(1)), "그램": ("g", Fraction(1)),
    "kg": ("g", Fraction(1000)), "킬로": ("g", Fraction(1000)), "년": ("month", Fraction(12)), "개월": ("month", Fraction(1)), "달": ("month", Fraction(1)),
    "years": ("month", Fraction(12)), "year": ("month", Fraction(12)), "months": ("month", Fraction(1)), "month": ("month", Fraction(1)),
    "oz": ("oz", Fraction(1)), "packs": ("piece", Fraction(1)), "pack": ("piece", Fraction(1)), "pieces": ("piece", Fraction(1)), "piece": ("piece", Fraction(1)),
    **{u: (u, Fraction(1)) for u in ("개", "장", "병", "캔", "권", "봉지", "팩", "롤", "알", "정", "회", "매", "박스", "인분", "일", "주")}}
_UNIT = "|".join(sorted(_SIZES, key=len, reverse=True))
_PACK = (rf"(?P<size>{_A})\s?(?P<unit>{_UNIT})(?![a-z])(?P<form>\s*(?:묶음|들이|입|세트|짜리|권|이용권|회원권|치|pack))?\s*(?:상품|제품)?\s*(?:에|은|는|이|가|for|at|is|costs|:)?\s*[₩$]?(?P<price>{_A}){_W}(?:짜리)?")
_PACKS_END = lazy(rf"(?:이면|면|인데|일 ?때|라면)?\s*(?:중(?:에(?:서)?)?|둘 ?중(?:에)?)?\s*,?\s*{_WHICH}\s*(?:더|제일|가장)?\s*{_CHEAP}[가-힣 ]*|,?\s*{_WHICH} {_CHEAP}(?: value)?")


def _packs(t: str) -> Optional[Answer]:
    """"500ml 1500원, 2L 4800원 중에 뭐가 더 싸?": what one piece, 100 ml or a month costs decides, not the price."""
    asks = _full(rf"{_WHICH} {_CHEAP}:?,?\s*(?P<rest>.+)", t)   # "which is cheaper: 1 for 1200 or a 10 pack for 9900"
    body = asks.group("rest") if asks else t
    head = _re(rf"(?:(?!{_A}\s?(?:{_UNIT}))[가-힣a-z]{{1,10}}\s?(?:은|는|이|가)?\s+){{0,2}}").match(body)
    at = head.end() if head else 0
    one = _re(rf"(?:a |an |the )?{_PACK}")
    rows: List[Tuple[str, Fraction, Fraction]] = []
    base = ""
    while len(rows) < 8:
        m = one.match(body, at)
        if not m:
            break
        kind, k = _SIZES[m.group("unit")]
        size, price = _amt(m.group("size")) * k, _amt(m.group("price"))
        if base and kind != base or not size:
            return None
        base = kind
        unit = "L" if m.group("unit") == "l" else m.group("unit")
        form = (m.group("form") or "").strip()
        rows.append((m.group("size") + ("" if unit.isascii() and len(unit) < 3 else "" if not unit.isascii() else " ") + unit + (" " + form if form and form != "짜리" else ""), size, price))
        at = m.end()
        sep = _re(r"\s*(?:,|/|이랑|랑|하고|이고|고|와|과|이나|vs\.?|versus|or|and)\s*(?:or |and )?").match(body, at)
        if sep and one.match(body, sep.end()):
            at = sep.end()
        else:
            break
    if len(rows) < 2 or not (body[at:].strip() == "" if asks else _PACKS_END.fullmatch(body[at:].strip())):
        return None
    per = 100 if base in ("ml", "g") and max(s for _, s, _ in rows) >= 100 else 1
    won, won_en = _won(t)
    rated = sorted(((p / s * per, said) for said, s, p in rows), key=lambda x: x[0])
    each_ko = {"ml": f"{per}ml에", "g": f"{per}g에", "month": "한 달에", "oz": "1oz에", "piece": "1개에"}.get(base, f"1{base}에")
    each_en = {"ml": f"per {per} ml", "g": f"per {per} g", "month": "a month", "oz": "per oz"}.get(base, "each")
    if rated[0][0] == rated[1][0]:
        return Answer(f"{each_ko} {_n(rated[0][0])}{won}으로 같습니다.", f"They cost the same: {_n(rated[0][0])}{won_en} {each_en}.")
    rest_ko = ", ".join(f"{i18n.josa(said, '은/는')} {_n(x)}{won}" for x, said in rated[1:])
    rest_en = ", ".join(f"{said} is {_n(x)}{won_en}" for x, said in rated[1:])
    return Answer(f"{i18n.josa(rated[0][1], '이/가')} 더 쌉니다. {each_ko} {_n(rated[0][0])}{won}이고, {rest_ko}입니다.", f"{rated[0][1]} is cheaper: {_n(rated[0][0])}{won_en} {each_en}, while {rest_en}.")


# --- so much a day ----------------------------------------------------------------------------------------------------------------
_CUPS = r"(?:잔|개|번|회|병|갑|캔|장|끼|권|판|조각|봉지|건|명)"


def _habit(t: str) -> Optional[Answer]:
    """"커피 한 잔 4500원, 하루 2잔, 한 달 22일이면 얼마야?"."""
    m = _full(rf"(?P<what>[가-힣 ]{{1,14}}?)?(?:은|는|이|가)?\s*(?:(?:한|1|하나)\s?{_CUPS}(?:에|당|이|은|는)?\s*)?(?P<p>{_A}){_W}(?:짜리(?:를)?|인데|이고|씩|을|를)?{_SEP}(?:하루에?|매일|일)\s*(?P<k>{_A}|한|두|세|네)\s?{_CUPS}(?:씩|를|을)?"
              rf"(?:\s*(?:마시|사|먹|타|쓰|피우|이용하)[가-힣]{{0,3}})?{_SEP}(?:(?:한|1) ?달(?:에|이면|은)?|월|매달)\s*(?:에\s*)?(?:(?P<d>\d{{1,3}})\s?일)?\s*(?:동안|기준|일하면|출근하면|마시면|먹으면|사면|타면)?{_TAIL_KO}", t)
    if not m:
        m = _full(rf"(?:(?:a |one |the )?(?P<what>[a-z ]{{1,20}}?) (?:is|costs) )?[₩$]?(?P<p>{_A}){_W}(?: (?:a|per|each) ?(?:cup|piece|one|time|ride)?)?,? (?:and (?:i (?:buy|drink|have|take) )?|i (?:buy|drink|have|take) )?(?P<k>{_A}|one|two|three|four)(?: (?:cups?|pieces?|times?|rides?|of them|bottles?|meals?))? (?:a|per|every) day,? (?:and |for )?"
                  rf"(?P<d>\d{{1,3}}) days? (?:a|per|every|each) month(?:[,.]? (?:how much is (?:that|it)|what does (?:that|it) cost|how much)(?: (?:a|per|in a) month)?)?", t)
    if not m:
        return None
    price, k, d = _amt(m.group("p")), _many(m.group("k")), int(m.group("d") or MONTH_DAYS)
    if not m.group("d") and not _re(r"(?:한|1) ?달|월|매달").search(t):
        return None
    sure = m.group("d") is not None
    return _result(t, price * k * d, f"{_n(price)} × 하루 {_n(k)} × {d}일입니다.{'' if sure else ' 한 달을 30일로 보았습니다.'}", f"It is {_n(price)} × {_n(k)} a day × {d} days.")


def _wage(t: str) -> Optional[Answer]:
    """"시급 12000원에 하루 6시간 주 4일 일하면 한 달에 얼마야?"."""
    m = _full(rf"(?:시급(?:이|은|으로)?|시간당)\s*(?P<p>{_A}){_W}(?:으로|에|이고|인데|을 받고|받고)?,?\s*(?:하루(?:에)?|일)\s*(?P<h>{_A})\s?시간(?:씩)?,?\s*(?:주|일주일에|(?:한|1) ?주에|주당)\s*(?P<d>[1-7])\s?(?:일|번|회)(?:씩|을)?\s*(?:일하|근무하|알바하|출근하|나가)?(?:면|이면|고)?,?\s*(?:(?P<per>(?:한|1) ?달|월|주|일주일|1년|일 ?년|연)(?:에|급|급은|급이|봉|봉은|이면|은|간)?)?\s*(?:세전\s*)?(?:수입|월급|급여|버는 ?돈)?(?:은|이)?{_TAIL_KO}", t)
    if not m:
        m = _full(rf"(?:if )?(?:i (?:earn|make|get) |at )?[₩$]?(?P<p>{_A}){_W} (?:an|per) hour,? (?:for |and )?(?P<h>{_A}) hours (?:a|per) day,? (?:and )?(?P<d>[1-7]) days (?:a|per) week[,.]? (?:how much (?:is (?:that|it)|do i (?:earn|make)|will i (?:earn|make))?|what is that) ?(?:(?:a|per|in a|every) (?P<per>month|week|year))?", t)
    if not m:
        return None
    week = _amt(m.group("p")) * _amt(m.group("h")) * int(m.group("d"))
    per = (m.group("per") or "").replace(" ", "")
    if per in ("주", "일주일", "week"):
        return _result(t, week, f"한 주에 {_n(_amt(m.group('h')) * int(m.group('d')))}시간입니다. 주휴수당과 세금은 넣지 않았습니다.", "Holiday pay and tax are left out.")
    k = 12 if per in ("1년", "일년", "연", "year") else 1
    return _result(t, week * WEEKS * k, f"한 주 {_n(week)}에 한 달 4.345주를 곱했습니다{' (12개월)' if k > 1 else ''}. 주휴수당과 세금은 넣지 않았습니다.",
                   f"That is {_n(week)} a week × 4.345 weeks a month{' × 12' if k > 1 else ''}. Holiday pay and tax are left out.")


def _subscribed(t: str) -> Optional[Answer]:
    """"월 구독료 9900원, 1년이면 얼마야?"."""
    m = _full(rf"(?:[가-힣a-z]{{1,10}}\s)?(?:월|매월|매달|(?:한|1) ?달에?)\s*(?:구독료|이용료|요금|회비|렌탈료|사용료|보험료|통신비|관리비|월세|비용)?(?:가|이|는|은)?\s*(?P<p>{_A}){_W}(?:인데|이고|씩|짜리|이면|을|를)?(?:\s*(?:구독|서비스))?{_SEP}(?P<n>{_A}|한|두|세)\s?(?P<u>년|개월|달|해)(?:이면|면|치|간|동안|을|를|에|은|는)?\s*(?:쓰면|내면|구독하면|이용하면|유지하면|모으면)?{_TAIL_KO}", t) \
        or _full(rf"(?:a |the )?(?:[a-z ]{{1,20}} (?:is|costs|at|of) )?[₩$]?(?P<p>{_A}){_W} (?:a|per|each) month,? (?:for )?(?P<n>{_A}|a|one|two|three) (?P<u>years?|months?)[,.]? (?:how much(?: is (?:that|it))?|what does (?:that|it) cost|in total)", t)
    if not m or _re(r"저축|적금|모으|금리|이자|이율|%|sav").search(t):
        return None
    months = _many(m.group("n")) * _YEARS[m.group("u")]
    return _result(t, _amt(m.group("p")) * months, f"{_n(_amt(m.group('p')))} × {_n(months)}개월입니다.", f"That is {_n(_amt(m.group('p')))} × {_n(months)} months.")


def _daily_count(t: str) -> Optional[Answer]:
    """"하루 만 보 걸으면 한 달에 몇 보야?"."""
    m = _full(rf"(?:하루에?|매일)\s*(?P<k>{_A})\s?(?P<u>보|걸음|쪽|페이지|분|시간|개|km|킬로|kcal|칼로리|ml|잔|문제|단어|자)(?:을|를|씩)?\s*(?:걷|걸으|읽|뛰|달리|마시|먹|외우|풀|쓰|운동하|공부하|하)[가-힣]{{0,2}}면\s*(?P<per>(?:한|1) ?달|일주일|(?:한|1) ?주|1년|일 ?년|(?P<n>\d{{1,4}})\s?일)(?:에|이면|동안|간|은|는)?\s*(?:총\s*)?몇\s?(?:보|걸음|쪽|페이지|분|시간|개|km|킬로|kcal|칼로리|ml|잔|문제|단어|자)[가-힣 ]*", t)
    if not m:
        return None
    per = m.group("per").replace(" ", "")
    d = int(m.group("n")) if m.group("n") else 7 if per in ("일주일", "한주", "1주") else 365 if per in ("1년", "일년") else MONTH_DAYS
    note = " 한 달을 30일로 보았습니다." if per in ("한달", "1달") else " 1년을 365일로 보았습니다." if d == 365 else ""
    x = _amt(m.group("k")) * d
    return Answer(f"{_n(x)}{m.group('u')}입니다.{note}", f"That is {_n(x)}.")


# --- prices, growth, savings ------------------------------------------------------------------------------------------------------
def _coupon(t: str) -> Optional[Answer]:
    """"5만원짜리를 30% 할인하고 쿠폰 5000원 더 쓰면 얼마야?"."""
    m = _full(rf"(?P<p>{_A}){_W}\s*(?:짜리)?\s*(?:[가-힣]{{1,8}}\s?)?(?:를|을|에서|에)?\s*(?P<r>{_A})\s?(?:%|퍼센트|프로)\s*(?:를|을)?\s*(?:할인(?:하고|받고|해서|된 ?가격에(?:서)?|에|한 ?다음|받은 ?다음)?|세일(?:하고|에|해서)?|깎고)\s*,?\s*(?:거기에\s*|거기서\s*|추가로\s*|또\s*)?"
              rf"(?:(?:할인 ?)?쿠폰(?:을|으로)?\s*(?P<c>{_A}){_W}(?:을|를|짜리(?:를)?)?|(?P<c2>{_A}){_W}\s*(?:짜리\s*)?(?:할인 ?)?쿠폰(?:을|까지|도)?|(?P<c3>{_A}){_W}(?:을|를)?)\s*(?:더|추가로|또|까지)?\s*(?:쓰|사용하|적용하|빼|깎|할인하|할인받으|받으)[가-힣]{{0,2}}면{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}[₩$]?(?P<p>{_A}){_W} (?:with |at |after )?(?:a )?(?P<r>{_A})\s?(?:%|percent) (?:off|discount),? (?:and |plus |then |with )+(?:a |an )?[₩$]?(?P<c>{_A}){_W} (?:coupon|voucher|off)", t)
    if not m:
        return None
    g = m.groupdict()
    price, rate, cut = _amt(g["p"]), _amt(g["r"]), _amt(g.get("c") or g.get("c2") or g.get("c3") or "0")
    if rate > 100:
        return None
    left = price * (100 - rate) / 100
    end = max(left - cut, Fraction(0))
    return _result(t, end, f"{_n(rate)}% 할인하면 {_n(left)}이고, 거기서 {i18n.josa(_n(cut), '을/를')} 더 뺐습니다.", f"{_n(rate)}% off makes it {_n(left)}, less {_n(cut)} more.")


def _growth(t: str) -> Optional[Answer]:
    """"매출 10억에서 매년 20%씩 크면 3년 뒤 얼마야?"."""
    m = _full(rf"(?:[가-힣]{{1,8}}\s?)?(?:이|가|은|는)?\s*(?:지금\s*|현재\s*)?(?P<p>{_A}){_W}\s*(?:에서|인데|이고|이|가|을|를|,)?\s*(?P<per>매년|연|해마다|매달|매월|월|다달이|매주)\s*(?P<r>{_A})\s?(?:%|퍼센트|프로)(?:씩)?\s*(?P<v>크|커지|늘|늘어나|성장하|오르|증가하|상승하|불어나|줄|줄어들|감소하|떨어지|내리)(?:면|으면|이면)?\s*,?\s*(?P<n>{_A}|한|두|세)\s?(?P<u>년|개월|달|주|해)\s?(?:뒤|후|이후|지나면|동안)?(?:에는|에|엔|는)?{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}(?:if )?(?:[a-z ]{{1,20}} (?:of|is|at) )?[₩$]?(?P<p>{_A}){_W},? (?:and )?(?P<v>grow|increase|rise|shrink|fall|drop)(?:s|ing)?(?: by)? (?P<r>{_A})\s?(?:%|percent) (?:a|per|every|each) (?P<per>year|month|week)[,.]? (?:for|in|after|what is it (?:in|after)|how much (?:is it )?(?:in|after)) (?P<n>{_A}|one|two|three) (?P<u>years?|months?|weeks?)", t)
    if not m:
        return None
    step = {"매년": 12, "연": 12, "해마다": 12, "year": 12, "매주": 0, "week": 0}.get(m.group("per"), 1)
    unit = {"주": 0, "week": 0, "weeks": 0}.get(m.group("u"), _YEARS.get(m.group("u"), 1))
    if bool(step) != bool(unit):
        return None
    k = _many(m.group("n")) * (Fraction(unit, step) if step else 1)
    if k.denominator != 1 or not 0 < k <= 600:
        return None
    sign = -1 if _re(r"줄|감소|떨어|내리|shrink|fall|drop").match(m.group("v")) else 1
    each = 1 + sign * _amt(m.group("r")) / 100
    if each < 0:
        return None
    return _result(t, _amt(m.group("p")) * each ** int(k), f"{_n(_amt(m.group('p')))}에 {i18n.josa(_n(each), '을/를')} {int(k)}번 곱했습니다.", f"That is {_n(_amt(m.group('p')))} × {_n(each)} {int(k)} times over.")


def _saved(t: str) -> Optional[Answer]:
    """"Save 500 dollars every month for 3 years at 4%": put in at the end of each month, with interest by the month."""
    m = _full(rf"{_HEAD_EN}(?:if i |i )?(?:save|put away|invest|deposit|saving) [₩$]?(?P<p>{_A}){_W} (?:a|per|each|every) month (?:for|over) (?P<n>{_A}|a|one|two|three|five) (?P<u>years?|months?),? (?:at|with|earning)(?: an?)? (?P<r>{_A})\s?(?:%|percent)(?: interest| a year| per year| yearly| annually)*(?:[,.]? (?:how much|what) (?:will i have|do i (?:have|get)|is that|will it be))?", t) \
        or _full(rf"(?:매달|매월|월)\s*(?P<p>{_A})\s?(?:달러|유로)(?:씩)?(?:을|를)?\s*(?:연\s*)?(?P<r>{_A})\s?(?:%|퍼센트|프로)(?:로|에)?\s*(?P<n>{_A})\s?(?P<u>년|개월)(?:간|동안)?\s*(?:저축|적금|모으|투자)[가-힣]{{0,3}}면?{_TAIL_KO}", t)
    if not m:
        return None
    months = _many(m.group("n")) * _YEARS[m.group("u")]
    if months.denominator != 1 or not 0 < months <= 1200:
        return None
    pay, rate = _amt(m.group("p")), float(_amt(m.group("r"))) / 1200
    end = float(pay) * (((1 + rate) ** int(months) - 1) / rate if rate else int(months))
    paid = pay * int(months)
    return _result(t, Fraction(round(end)), f"넣은 돈이 {_n(paid)}, 이자가 {_n(Fraction(round(end)) - paid)}입니다. 매달 말에 넣고 월 복리로 계산했으며 세금은 빼지 않았습니다.",
                   f"You put in {_n(paid)} and earn {_n(Fraction(round(end)) - paid)}. I took deposits at the end of each month, monthly compounding, and no tax.")


# --- when it ends -----------------------------------------------------------------------------------------------------------------
_START = {"오늘": 0, "내일": 1, "모레": 2, "today": 0, "tomorrow": 1}


def _finishes(t: str) -> Optional[Answer]:
    """"내일부터 하루 20페이지씩 300페이지 책 읽으면 언제 끝나?": the first day counts."""
    u = r"(?:페이지|쪽|장|문제|강|단어|개|챕터|km|킬로|화|편)"
    m = _full(rf"(?:(?P<s>오늘|내일|모레)부터\s*)?(?:하루에?|매일)\s*(?P<k>{_A})\s?{u}(?:씩)?\s*(?:읽으면|풀면|보면|하면)?,?\s*(?:총\s*)?(?P<n>{_A})\s?{u}(?:짜리|인|의)?\s*(?:[가-힣]{{1,8}}?)?(?:을|를)?\s*(?:읽으면|풀면|보면|외우면|하면|끝내려면|읽는데|다 ?읽으면|다 ?보면|다 ?풀면)?\s*(?:언제|며칠에|며칟날)\s*(?:다\s*)?(?:끝나|끝낼|마치|다 ?읽|완료|읽)[가-힣 ]*", t) \
        or _full(rf"(?:if i )?(?:read|do|solve|watch) (?P<k>{_A}) (?:pages|problems|episodes|words|chapters) (?:a|per|every) day(?: (?:from|starting) (?P<s>today|tomorrow))?,? (?:when (?:do|will) i finish|when is) (?:a |the )?(?P<n>{_A})[ -](?:pages?|problems|episodes|words|chapters)(?: book)?(?: (?:done|finished))?", t)
    if not m:
        return None
    k, n = _amt(m.group("k")), _amt(m.group("n"))
    days = -(-n // k)
    if not 0 < days <= 36500:
        return None
    first = _START[m.group("s") or "오늘"]
    day = datetime.date.today() + datetime.timedelta(days=first + int(days) - 1)
    start_ko, start_en = m.group("s") or "오늘", ("today", "tomorrow", "the day after tomorrow")[first]
    return Answer(f"{day.isoformat()} {_DAYS_KO[day.weekday()]}요일에 끝납니다. {start_ko}부터 {int(days)}일 걸립니다.", f"You finish on {day.isoformat()}, a {_DAYS_EN[day.weekday()]}: {int(days)} days, starting {start_en}.")


def _span(h: Optional[str], m: Optional[str], half: Optional[str] = None) -> int:
    return int(h or 0) * 60 + (30 if half else int(m or 0))


def _in_a_row(t: str) -> Optional[Answer]:
    """"회의 1시간 30분짜리 3개 연속으로 하면 9시에 시작해서 몇 시에 끝나?"."""
    span = r"(?:(?P<h>\d{1,2})\s?시간(?:\s?(?:(?P<m>\d{1,2})\s?분|(?P<half>반)))?|(?P<only>\d{1,3})\s?분)"
    start = r"(?:(?P<ap>오전|오후|아침|저녁|밤)\s*)?(?P<sh>\d{1,2})(?:시(?:\s?(?:(?P<sm>\d{1,2})분|(?P<shalf>반)))?|:(?P<sc>\d{2}))(?:에|부터)?\s*(?:시작(?:해서|하면|하고|해)?)?"
    many = r"(?P<n>\d{1,2}|한|두|세|네|다섯|여섯)\s?(?:개|번|건|회|타임|교시|과목|편)(?:를|을)?\s*(?:연속(?:으로)?|이어서|연달아|연이어|잇달아)?\s*(?:하면|들으면|보면|진행하면|있으면|이면|하고)?"
    what = r"(?:[가-힣]{1,8}\s*(?:이|가|을|를|은|는)?\s*)?"
    end = r"\s*몇\s?시(?:에|쯤|면)?\s*(?:다\s*)?(?:끝나|끝|마치|마쳐)[가-힣 ]*"
    m = _full(rf"{what}{span}(?:짜리|씩)?\s*{what}{many},?\s*{start},?{end}", t) or _full(rf"{start},?\s*{what}{span}(?:짜리|씩)?\s*{what}{many},?{end}", t)
    if not m:
        m = _full(r"(?P<n>\d{1,2}|two|three|four|five) (?:meetings|classes|sessions|calls|movies) of (?:(?P<h>\d{1,2}) hours?(?: (?:and )?(?P<m>\d{1,2}) minutes)?|(?P<only>\d{1,3}) minutes)(?: each)?(?: in a row| back to back)?,? (?:starting|from|start) (?:at )?(?P<sh>\d{1,2})(?::(?P<sc>\d{2}))? ?(?P<ap>am|pm)?[,.]? (?:when|what time) (?:do|will|does|are|is) (?:they|it|i)(?: be)? (?:end|finish|done|over)", t)
    if not m:
        return None
    g = m.groupdict()
    each = int(g["only"]) if g["only"] else _span(g["h"], g["m"], g.get("half"))
    hour = int(g["sh"])
    if hour > 24 or not each:
        return None
    if g.get("ap") in ("오후", "저녁", "밤", "pm") and hour < 12:
        hour += 12
    at = hour * 60 + _span(None, g.get("sm") or g.get("sc"), g.get("shalf"))
    total = each * int(_many(g["n"]))
    over, left = divmod(at + total, 1440)
    h, mi = divmod(left, 60)
    face = f"{'오전' if h < 12 else '오후'} {(h - 1) % 12 + 1}시" + (f" {mi}분" if mi else "")
    long = " ".join(x for x in (f"{total // 60}시간" if total >= 60 else "", f"{total % 60}분" if total % 60 else "") if x)
    later = f"{over}일 뒤 " if over > 1 else "다음 날 " if over else ""
    return Answer(f"{later}{face}({h:02d}:{mi:02d})에 끝납니다. 모두 {long}이고 쉬는 시간은 넣지 않았습니다.", f"They end at {h:02d}:{mi:02d}{' the next day' if over else ''}: {total // 60} h {total % 60} min in all, with no breaks.")


def _weekdays(t: str) -> Optional[Answer]:
    """"3월 1일부터 5월 20일까지 평일만 며칠이야?": both ends count."""
    d = r"(\d{4}\s?[-./년]\s?\d{1,2}\s?[-./월]\s?\d{1,2}일?|\d{1,2}\s?[./월]\s?\d{1,2}일?|오늘|내일)"
    m = _full(rf"{d}\s*(?:부터|에서|~)\s*{d}\s*(?:까지)?(?:는|은|의|에)?\s*(?:평일|주중|영업일|근무일|(?P<end>주말))(?:만|은|는|이|로|수는|수)?\s*(?:세면|따지면|치면|계산하면)?\s*(?:총\s*)?(?:며칠|몇 ?일)[가-힣 ]*", t)
    if not m:
        return None
    today = datetime.date.today()

    def day(x: str, year: int) -> datetime.date:
        if x in ("오늘", "내일"):
            return today + datetime.timedelta(days=_START[x])
        nums = [int(k) for k in re.findall(r"\d+", x)]
        return _day(x) if len(nums) == 3 else datetime.date(year, *nums)
    a = day(m.group(1), today.year)
    b = day(m.group(2), a.year)
    b = b.replace(year=b.year + 1) if b < a and len(re.findall(r"\d+", m.group(2))) == 2 else b
    if not 0 <= (b - a).days <= 36600:
        return None
    count = sum(1 for k in range((b - a).days + 1) if ((a + datetime.timedelta(days=k)).weekday() >= 5) == bool(m.group("end")))
    word = "주말" if m.group("end") else "평일"
    return Answer(f"{word}은 {count:,}일입니다. {a.isoformat()}과 {b.isoformat()}을 모두 세었고, 공휴일은 따로 빼지 않았습니다.", f"{count:,} days, both ends counted and holidays not taken out.")


_READERS: List[Any] = [_plans, _packs, _habit, _wage, _subscribed, _daily_count, _coupon, _growth, _saved, _finishes, _in_a_row, _weekdays]
_MAY_BE = lazy(r"월|달|년|하루|매일|시급|시간당|쿠폰|할인|매년|연속|이어서|연달아|평일|주중|주말|영업일|근무일|싸|싼|저렴|이득|유리|나아|낫|\b(?:month|cheaper|better|a day|coupon|voucher|grow\w*|increas\w*|shrink\w*|save|saving|invest|deposit|in a row|back to back|starting|hour)\b")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a question of one of these kinds, or None when `text` is something else."""
    low = text.lower()
    if len(text) > MAX_CHARS or ":" in text and not re.search(r"\d:\d|cheaper:", low) or not re.search(r"\d|만|천", text) or not _MAY_BE.search(low):
        return None
    return _answer(numerals.plain(re.sub(r"(?<![\d가-힣])(만|천)(?=\s?(?:원|보|걸음))", r"1\1", text)), lang, _READERS)


__all__ = ["answer"]
