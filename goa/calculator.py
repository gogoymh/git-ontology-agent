"""Sums asked for in one sentence, answered at once: nothing is stored and no work is opened.

Every reader matches the whole sentence with every amount it needs in it, so a change of open work ("단가를 2만원으로"), a
what-if and a question about a value are never taken for one. What only the outside world knows, such as an exchange
rate, is used when the message says it and asked for when it does not; what is assumed, such as 10% VAT, is said."""
from __future__ import annotations

import datetime
import functools
import re
import threading
from fractions import Fraction
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

from . import arith, i18n, log

_log = log.get("calculator")

VAT = 10          # percent, the rate in Korea
MAX_CHARS = 200
_A = arith.AMOUNT
_W = r"\s?(?:원|won|krw|달러|dollars?|usd)?"
# How such a question ends and begins.
_TAIL_KO = (r"\s*(?:은|는|이|가|을|를|의 ?값은|하면|이면|면)?\s*(?:다|전부|모두|총)?\s*(?:값(?:이|은)?\s*)?"
            r"(?:얼마(?:지|야|예요|에요|인가요|일까|죠|니|나 ?돼|가 ?돼|나 ?되나요|인지)?(?:\s*(?:알려|계산해)\s*(?:줘|주세요))?|몇 ?(?:이야|야|이지|이에요|인가요)?|뭐야"
            r"|(?:좀 )?(?:계산|구)(?:해|하)?\s*(?:줘|주세요|줄래|봐|기)?|(?:알려|구해|말해) ?(?:줘|주세요))?")
_HEAD_EN = r"(?:(?:please|hey|ok|so|and),?\s+)*(?:(?:can|could) you\s+)?(?:what(?:['’]s| is| are| would be)|how much is|calculate|compute|work out|tell me)?\s*"


class Answer(NamedTuple):
    ko: str
    en: str


class NeedsFact(Exception):
    """What has to be told before this can be worked out, as a sentence in both languages."""

    def __init__(self, ko: str, en: str):
        super().__init__(en)
        self.said = Answer(ko, en)


def _n(x: Any) -> str:
    x = arith.tidy(x) if isinstance(x, Fraction) else x
    return i18n.number(x)


def _amt(text: str) -> Fraction:
    return arith.exact(arith.amount(text))


def _won(text: str) -> Tuple[str, str]:
    """The money word an answer repeats after its amount."""
    if _re(r"원|₩|won|krw").search(text):
        return "원", " won"
    if _re(r"\$|달러|dollar|usd").search(text):
        return "달러", " dollars"
    return "", ""


_kept = threading.local()


def last_value() -> Optional[Fraction]:
    """The exact value of the sum this thread answered last, once; an answer shows two decimals of it."""
    value, _kept.value = getattr(_kept, "value", None), None
    return value


def _result(t: str, value: Fraction, how_ko: str = "", how_en: str = "") -> Answer:
    _kept.value = value
    ko, en = _won(t)
    tail_ko = f" {how_ko}" if how_ko else ""
    tail_en = f" {how_en}" if how_en else ""
    return Answer(f"{_n(value)}{ko}입니다.{tail_ko}", f"That is {_n(value)}{en}.{tail_en}")


@functools.lru_cache(maxsize=256)
def _re(pattern: str) -> "re.Pattern[str]":
    """`pattern`, compiled once: the readers have more of them than the 512 `re` keeps for the whole program."""
    return re.compile(pattern)


def _full(pattern: str, t: str) -> Optional["re.Match[str]"]:
    return _re(pattern).fullmatch(t)


# --- the readers ---------------------------------------------------------------------------------------------------------
def _vat(t: str) -> Optional[Answer]:
    rate = VAT
    note_ko, note_en = f"부가세율은 {VAT}%로 계산했습니다.", f"I used a VAT rate of {VAT}%."
    m = _full(rf"({_A}){_W}\s*(?:의|에 ?대한)?\s*(?:부가세|부가가치세|vat)(?:만)?{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}(?:the )?vat (?:on|of|for) [₩$]?({_A}){_W}", t)
    if m:
        return _result(t, _amt(m.group(1)) * rate / 100, note_ko, note_en)
    m = _full(rf"(?:부가세|vat)\s?(?:를|을)?\s?포함(?:한|해서|된|하여|금액이?|가격이?)?\s*({_A}){_W}\s*(?:이면|면|이라면|의|일 ?때|에서)?\s*(?:부가세 ?(?:뺀|제외)[가-힣 ]*|공급가액?|원가|공급 ?가격){_TAIL_KO}", t) \
        or _full(rf"({_A}){_W}\s*(?:이|가)?\s*(?:부가세|vat)\s?포함(?:이면|이라면|일 ?때|가격이면|금액이면|된 ?금액이면)?,?\s*(?:공급가액?|부가세 ?(?:뺀|제외)[가-힣 ]*){_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}[₩$]?({_A}){_W} (?:including|incl\.?|with) vat (?:without|before|excluding|net of) (?:vat|it)", t)
    if m:
        gross = _amt(m.group(1))
        net = gross * 100 / (100 + rate)
        return _result(t, net, f"부가세는 {_n(gross - net)}입니다. {note_ko}", f"The VAT in it is {_n(gross - net)}. {note_en}")
    m = _full(rf"({_A}){_W}\s*(?:에|에다)?\s*(?:부가세|vat)(?:를|을)?\s?(?:포함|더|추가|붙이|합)(?:하면|한|한 ?금액|해서|해|면)?{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}[₩$]?({_A}){_W} (?:plus|with|including) vat", t)
    if m:
        return _result(t, _amt(m.group(1)) * (100 + rate) / 100, note_ko, note_en)
    return None


_DOWN = r"할인|떼|공제|제하|빼|깎|내리|내려|줄|낮|감|인하|하락|off|less|discount"


def _percent(t: str) -> Optional[Answer]:
    pc = r"\s?(?:%|퍼센트|프로|percent)"
    m = _full(rf"({_A}){_W}\s*(?:의|에 ?대한)\s*({_A}){pc}{_TAIL_KO}", t)
    if m:
        return _result(t, _amt(m.group(1)) * _amt(m.group(2)) / 100)
    m = _full(rf"{_HEAD_EN}({_A}){pc} of [₩$]?({_A}){_W}", t)
    if m:
        return _result(t, _amt(m.group(1)) * _amt(m.group(2)) / 100)
    verbs = (r"(?:할인(?:하면|된 ?가격|한 ?가격|한 ?금액|받으면|가|해서)?|빼면|떼면|떼고 ?나면|공제하면|제하면|깎으면|내리면|내려가면|줄이면|줄면|낮추면|감소하면|인하하면|하락하면"
             r"|올리면|오르면|올라가면|늘리면|늘면|높이면|증가하면|인상하면|상승하면|더하면|붙이면|추가하면)")
    m = _full(rf"({_A}){_W}\s*(?:에서|에|에다|을|를|이|가|짜리(?:를|에서)?)?\s*({_A}){pc}(?:를|을)?\s*({verbs}){_TAIL_KO}", t)
    if m:
        p = _amt(m.group(2)) * (-1 if re.search(_DOWN, m.group(3)) else 1)
        return _result(t, _amt(m.group(1)) * (100 + p) / 100)
    m = _full(rf"{_HEAD_EN}[₩$]?({_A}){_W} (?:with |at |after )?(?:a |an )?({_A}){pc} (off|discount|less|more|increase|raise)", t)
    if m:
        p = _amt(m.group(2)) * (-1 if re.search(_DOWN, m.group(3)) else 1)
        return _result(t, _amt(m.group(1)) * (100 + p) / 100)
    m = _full(rf"{_HEAD_EN}({_A}){pc} (off|more than) [₩$]?({_A}){_W}", t)
    if m:
        p = _amt(m.group(1)) * (-1 if m.group(2) == "off" else 1)
        return _result(t, _amt(m.group(3)) * (100 + p) / 100)
    m = _full(rf"({_A}){_W}\s*(?:은|는|이|가)\s*({_A}){_W}\s*(?:의|에서|대비)\s*몇\s?(?:%|퍼센트|프로)(?:야|지|이야|예요|이에요|인가요|인지|를 ?차지해)?", t)
    part, of = (m.group(1), m.group(2)) if m else ("", "")
    if not m:
        m = _full(rf"(?:what (?:%|percent(?:age)?)) of [₩$]?({_A}){_W} is [₩$]?({_A}){_W}", t)
        part, of = (m.group(2), m.group(1)) if m else ("", "")
    if not m:
        m = _full(rf"[₩$]?({_A}){_W} is what (?:%|percent(?:age)?) of [₩$]?({_A}){_W}", t)
        part, of = (m.group(1), m.group(2)) if m else ("", "")
    if m:
        share = _amt(part) / _amt(of) * 100
        return Answer(f"{_n(share)}%입니다.", f"That is {_n(share)}%.")
    m = _full(rf"({_A}){_W}\s*에서\s*({_A}){_W}\s*(?:으로|로|원으로|이|가)?\s*(?:되|됐|된|오르|올랐|내리|내렸|늘|줄|바뀌|바뀐|변하|증가|감소|떨어)[가-힣]*,?\s*(?:면 )?몇\s?(?:%|퍼센트|프로)[가-힣 ]*", t) \
        or _full(rf"(?:what (?:is )?(?:the )?(?:%|percent(?:age)?) (?:change|increase|decrease) (?:is )?)?from [₩$]?({_A}){_W} to [₩$]?({_A}){_W}(?: (?:in|as a) percent(?:age)?)?", t)
    if m and (_re(r"[가-힣]").search(t) or "percent" in t or "%" in t):
        a, b = _amt(m.group(1)), _amt(m.group(2))
        change = (b - a) / a * 100
        return Answer(f"{_n(abs(change))}% {'올랐' if change >= 0 else '내렸'}습니다. {_n(a)}에서 {_n(b)}이 되면 차이는 {_n(abs(b - a))}입니다.",
                      f"That is {_n(abs(change))}% {'up' if change >= 0 else 'down'}: the difference is {_n(abs(b - a))}.")
    return None


def _split(t: str) -> Optional[Answer]:
    m = _full(rf"({_A})\s?(?:명|인|사람)(?:이서|이|으로|에서|끼리|의)?\s*({_A}){_W}(?:을|를|짜리)?\s*(?:더치 ?페이|나누|나눠|n ?분의 ?1|엔빵|똑같이 나누)[가-힣 ]*?,?\s*"
              rf"(?:(?:1|한)\s?(?:인|명|사람)\s?당|각자|인당|한 ?사람(?:이|은)?)?{_TAIL_KO}", t)
    total, people = (m.group(2), m.group(1)) if m else ("", "")
    if not m:
        m = _full(rf"({_A}){_W}(?:을|를)?\s*({_A})\s?(?:명|인|사람)(?:이서|이|으로|에서|에게|끼리)?\s*(?:똑같이 )?(?:더치 ?페이|나누|나눠|엔빵)[가-힣 ]*?,?\s*"
                  rf"(?:(?:1|한)\s?(?:인|명|사람)\s?당|각자|인당)?{_TAIL_KO}", t)
        total, people = (m.group(1), m.group(2)) if m else ("", "")
    if not m:
        m = _full(rf"{_HEAD_EN}(?:split|divide|share) [₩$]?({_A}){_W} (?:between|among|by|across|amongst) ({_A})(?: (?:people|persons|friends|of us|ways))?(?: (?:equally|evenly))?", t)
        total, people = (m.group(1), m.group(2)) if m else ("", "")
    if not m:
        return None
    each = _amt(total) / _amt(people)
    ko, en = _won(t)
    return Answer(f"1인당 {_n(each)}{ko}입니다.", f"That is {_n(each)}{en} each.")


def _average(t: str) -> Optional[Answer]:
    m = _full(rf"(\d.*?)\s*(?:의)?\s*(평균|합계?|총합)(?:은|는|이|을|를)?{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}(?:the )?(average|mean|sum|total) of (\d.*)", t)
    if not m:
        return None
    a, b = m.groups()
    kind, said = (a, b) if a in ("average", "mean", "sum", "total") else (b, a)
    # the amounts first and what is between them after: one pattern for both would try every way to cut "1만 1만 1만"
    if not _full(r"#(?:\s?점)?(?:(?:\s*,\s*|\s+and\s+|\s*(?:와|과|랑|이랑|하고)\s*|\s+)#(?:\s?점)?)+", _re(_A).sub("#", _re(r"(?<=\d),(?=\s|\d{1,2}(?!\d)|\d{4})").sub(" , ", said)).replace("# , #", "#, #")):
        return None
    nums = [_amt(x.group()) for x in re.finditer(_A, _re(r"(?<=\d),(?=\s|\d{1,2}(?!\d)|\d{4})").sub(" ; ", said))]
    if len(nums) < 2:  # "100,200,300": one number or three, which `stats` reads
        return None
    out = sum(nums) / (len(nums) if kind in ("평균", "average", "mean") else 1)
    return Answer(f"{i18n.josa(kind, '은/는')} {_n(out)}입니다.", f"The {kind} is {_n(out)}.")


def _rates(t: str) -> Optional[Answer]:
    m = _full(rf"평당\s*({_A}){_W}(?:짜리|에|이고|인데|으로|,)?\s*({_A})\s?평(?:짜리)?(?:이면|이라면|의 ?가격은|은|는)?{_TAIL_KO}", t) \
        or _full(rf"({_A})\s?평(?:짜리)?(?:이|인데|에|이고|,)?\s*평당\s*({_A}){_W}(?:이면|이라면|이|면)?{_TAIL_KO}", t)
    if m:
        value = _amt(m.group(1)) * _amt(m.group(2))
        return Answer(f"{_n(value)}원입니다.", f"That is {_n(value)} won.")
    if _re(r"\broas\b|로아스|광고 ?수익률").search(t):
        spent = _re(rf"(?:광고비?|비용|집행|ad spend|spent|spend|spending|cost)\D{{0,12}}?({_A})").search(t) or _re(rf"({_A}){_W} (?:on ads|in ads|ad spend)").search(t)
        earned = _re(rf"(?:매출|수익|벌|revenue|sales|earned|made)\D{{0,12}}?({_A})").search(t)
        if spent and earned and len(re.findall(_A, t)) == 2:
            value = _amt(earned.group(1)) / _amt(spent.group(1)) * 100
            return Answer(f"ROAS는 {_n(value)}%입니다. 매출을 광고비로 나눈 값입니다.", f"The ROAS is {_n(value)}%: revenue over ad spend.")
    return None


_MONEY = {"달러": "달러", "불": "달러", "dollar": "달러", "usd": "달러", "유로": "유로", "euro": "유로", "eur": "유로", "엔": "엔", "yen": "엔", "jpy": "엔",
          "위안": "위안", "yuan": "위안", "cny": "위안", "파운드": "파운드", "gbp": "파운드", "원": "원", "won": "원", "krw": "원"}
_CUR = r"(달러|불|유로|엔|위안|파운드|dollars?|usd|euros?|eur|yen|jpy|yuan|cny|gbp|원|won|krw)"
_EN_MONEY = {"달러": "dollars", "유로": "euros", "엔": "yen", "위안": "yuan", "파운드": "pounds", "원": "won"}


def _exchange(t: str) -> Optional[Answer]:
    rate = _re(rf"(?:환율(?:은|이|을)?|(?:exchange )?rate(?: is| of)?|at)\s*(?:1\s?{_CUR}(?:에|당|는|=)?\s*)?[₩$]?({_A})\s?(?:원|won|krw)?(?:이면|일 ?때|으로|이야|로|per [a-z]+)?").search(t)
    left = (t[:rate.start()] + " " + t[rate.end():]).strip(" ,.?") if rate else t.strip(" ,.?")
    m = _full(rf"({_A})\s?{_CUR}(?:은|는|이|가|을|를)?\s*(?:한국 ?돈으로 ?|원화로 ?)?(?:몇|얼마|how many)?\s*{_CUR}?(?:이야|야|이지|지|인가요|예요|이에요|로|으로|얼마야|얼마)?(?:\s*(?:얼마야|바꾸면 ?얼마야|환산해 ?줘|이야))?", left) \
        or _full(rf"(?:how much is|what is|convert)\s*\$?({_A})\s?{_CUR}? (?:in|to|into) {_CUR}", left)
    if not m or not m.group(2) and "$" not in t:
        return None
    a = _MONEY[_re(r"(?<=[a-z])s$").sub("", m.group(2))] if m.group(2) else "달러"
    b = _MONEY[_re(r"(?<=[a-z])s$").sub("", m.group(3))] if m.group(3) else ""
    if not b and (a == "원" or not _re(r"얼마|환산|한국 ?돈|원화").search(t)):
        return None
    b = b or "원"
    if a == b or "원" not in (a, b):
        return None
    if not rate:
        other = b if a == "원" else a
        raise NeedsFact(f"환율은 매일 바뀌어서 제가 정할 수 없습니다. ‘{m.group(1)}{a}는 몇 {b}이야? 환율 1400원’처럼 1{other}에 몇 원인지 함께 알려 주세요.",
                        f"Exchange rates change every day, so I don't assume one. Tell me how many won one {_EN_MONEY[other].rstrip('s')} is, "
                        f"like “{m.group(1)} {_EN_MONEY[a]} in {_EN_MONEY[b]}, rate 1400”.")
    r = _amt(rate.group(2))
    hundred = "엔" in (a, b) and r >= 100 and not rate.group(1)   # the rate of the yen is quoted for a hundred of them
    value = _amt(m.group(1)) * (r / 100 if hundred else r) if b == "원" else _amt(m.group(1)) / (r / 100 if hundred else r)
    each_ko, each_en = ("100엔에 ", " per 100 yen") if hundred else ("", "")
    return Answer(f"{_n(value)}{b}입니다. 말씀하신 환율 {each_ko}{_n(r)}원으로 계산했습니다.", f"That is {_n(value)} {_EN_MONEY[b]}, at the rate of {_n(r)}{each_en} you gave.")


# unit -> (what it measures, how many of the smallest one it is, its name in an answer)
_UNITS = {}
for _kind, _rows in {
    "time": (("초", 1, "second seconds sec secs"), ("분", 60, "minute minutes min mins"), ("시간", 3600, "hour hours hr hrs"), ("일", 86400, "day days"), ("주", 604800, "week weeks")),
    "length": (("mm", 1, "밀리미터 millimeters"), ("cm", 10, "센티미터 센티 centimeters"), ("m", 1000, "미터 meters meter"), ("km", 10 ** 6, "킬로미터 kilometers"),
               ("인치", Fraction(127, 5), "inch inches"), ("피트", Fraction(1524, 5), "ft feet foot"), ("마일", Fraction(1609344), "mile miles")),
    "weight": (("mg", 1, "밀리그램"), ("g", 1000, "그램 grams gram"), ("kg", 10 ** 6, "킬로그램 킬로 kilograms kilos"), ("톤", 10 ** 9, "ton tons t"),
               ("파운드", Fraction(45359237, 100), "lb lbs pounds"), ("온스", Fraction(45359237, 1600), "oz ounces")),
    "volume": (("ml", 1, "밀리리터 milliliters"), ("l", 1000, "리터 liters liter litres")),
    "area": (("㎡", 121, "m2 m² 제곱미터 square meters|square meters"), ("평", 400, "pyeong")),
    "data": (("kb", 1, ""), ("mb", 1024, "메가"), ("gb", 1024 ** 2, "기가"), ("tb", 1024 ** 3, "테라")),
}.items():
    for _name, _size, _other in _rows:
        for _w in [_name, *([w for part in _other.split("|") for w in ([part] if " " in part and "|" in _other and part.startswith("square") else part.split())])]:
            if _w not in ("square",):
                _UNITS[_w] = (_kind, Fraction(_size), _name)
_UNITS["square meters"] = _UNITS["㎡"]
_UNITS["meters"] = _UNITS["m"]
_EN_UNIT = {"초": "seconds", "분": "minutes", "시간": "hours", "일": "days", "주": "weeks", "인치": "inches", "피트": "feet", "마일": "miles", "톤": "tons",
            "파운드": "pounds", "온스": "ounces", "평": "pyeong", "㎡": "m²"}
_U = "(" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + ")"


def _units(t: str) -> Optional[Answer]:
    t = _re(r"(?<=[가-힣] )며칠").sub("몇 일", t)
    m = _full(rf"(?:섭씨|화씨)?\s*(-?{_A})\s?(?:도|°|degrees?)?\s?(?:c|f|℃|℉|celsius|fahrenheit)?(?:는|은|를|을)?\s*(?:섭씨|화씨|in |to )?.{{0,24}}", t)
    if m and _re(r"섭씨|화씨|celsius|fahrenheit|℃|℉").search(t):
        first = _re(r"섭씨|celsius|℃|화씨|fahrenheit|℉").search(t)
        x = _amt(m.group(1).lstrip("-")) * (-1 if m.group(1).startswith("-") else 1)
        if first and first.group() in ("섭씨", "celsius", "℃"):
            return Answer(f"화씨 {_n(x * 9 / 5 + 32)}도입니다.", f"That is {_n(x * 9 / 5 + 32)} °F.")
        return Answer(f"섭씨 {_n((x - 32) * 5 / 9)}도입니다.", f"That is {_n((x - 32) * 5 / 9)} °C.")
    m = _full(rf"({_A})\s?{_U}(?:은|는|이|가|을|를)?\s*(?:몇|얼마나)\s?{_U}(?:이야|야|이지|지|인가요|예요|이에요|인지|이니|이죠|죠|일까)?", t) \
        or _full(rf"({_A})\s?{_U}(?:을|를)\s*{_U}(?:으로|로)(?:\s*(?:바꾸|바꿔|환산|변환|고치)[가-힣 ]*)?(?:얼마[가-힣]*)?", t) \
        or _full(rf"(?:convert |what is |how much is )?({_A})\s?{_U} (?:in|to|into) {_U}", t)
    swap = None
    if not m:
        swap = _full(rf"how many {_U} (?:are )?(?:in|is) ({_A})\s?{_U}", t)
    if not m and not swap:
        return None
    n, a, b = m.groups() if m else (swap.group(2), swap.group(3), swap.group(1))
    a, b = _UNITS[a], _UNITS[b]
    if a[0] != b[0] or a[2] == b[2]:
        return None
    value = _amt(n) * a[1] / b[1]
    return Answer(f"{_n(value)}{b[2] if b[2] in _EN_UNIT else ' ' + b[2]}입니다.", f"That is {_n(value)} {_EN_UNIT.get(b[2], b[2])}.")


_DATE = r"(?:(\d{4})\s?[-./년]\s?(\d{1,2})\s?[-./월]\s?(\d{1,2})일?|(오늘|today))"
_DAYS_KO = "월화수목금토일"
_DAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_SPAN = {"일": 1, "day": 1, "days": 1, "주": 7, "week": 7, "weeks": 7}


def _date(g: Tuple[Any, ...]) -> datetime.date:
    return datetime.date.today() if g[3] else datetime.date(int(g[0]), int(g[1]), int(g[2]))


def _as_of(t: str) -> Answer:
    """What day "today" was taken for, when `t` says it."""
    now = datetime.date.today().isoformat()
    return Answer(f" 기준일은 오늘({now})입니다.", f" Today is {now}.") if _re(r"오늘|today").search(t) else Answer("", "")


def _dates(t: str) -> Optional[Answer]:
    m = _full(rf"{_DATE}\s*(?:부터|에서|과|와|~)\s*{_DATE}\s*(?:까지|사이(?:는|에)?)?(?:는|은)?\s*(?:총 ?)?(?:며칠|몇 ?일|날짜 ?차이)[가-힣 ]*", t) \
        or _full(rf"(?:how many|number of) days (?:are there )?(?:from|between) {_DATE} (?:to|and|until|till) {_DATE}", t) \
        or _full(rf"days (?:from|between) {_DATE} (?:to|and|until|till) {_DATE}", t)
    if m:
        a, b = _date(m.groups()[:4]), _date(m.groups()[4:])
        n = (b - a).days
        return Answer(f"{_n(abs(n))}일입니다. 첫날은 세지 않았고, 첫날도 세면 {_n(abs(n) + 1)}일입니다.{_as_of(t).ko}",
                      f"That is {_n(abs(n))} days, not counting the first one ({_n(abs(n) + 1)} with it).{_as_of(t).en}")
    m = _full(rf"{_DATE}\s*(?:에서|부터|로부터|의)?\s*(\d{{1,6}})\s?(일|주)\s?(?:일 ?)?(뒤|후|전|이후|이전|지나면)(?:는|은|가|이|로)?\s*[가-힣 ]*", t)
    if m:
        *d, n, unit, way = m.groups()
        sign = -1 if way in ("전", "이전") else 1
    else:
        m = _full(rf"(?:what (?:date|day) (?:is|was|will be) |when is )?(\d{{1,6}}) (days?|weeks?) (after|from|before|prior to) {_DATE}", t)
        if not m:
            m2 = _full(rf"{_DATE}(?:은|는|이)?\s*무슨 ?요일[가-힣 ]*", t) or _full(rf"(?:what|which) (?:day(?: of the week)?|weekday) (?:is|was|will be|does) {_DATE}(?: fall on)?", t)
            if not m2:
                return None
            day = _date(m2.groups()[:4])
            return Answer(f"{_DAYS_KO[day.weekday()]}요일입니다.{_as_of(t).ko}", f"It is a {_DAYS_EN[day.weekday()]}.{_as_of(t).en}")
        n, unit, way, *d = m.groups()
        sign = -1 if way in ("before", "prior to") else 1
    day = _date(tuple(d)) + datetime.timedelta(days=sign * int(n) * _SPAN[unit])
    return Answer(f"{day.isoformat()} {_DAYS_KO[day.weekday()]}요일입니다.{_as_of(t).ko}", f"That is {day.isoformat()}, a {_DAYS_EN[day.weekday()]}.{_as_of(t).en}")


_ASKS = re.compile(r"[?？=]\s*$|얼마|몇|계산|구해|\b(?:what|how much|calculate|compute|work out)\b|뭐야")


def _plain(t: str) -> Optional[Answer]:
    """"(3 + 4) * 12 계산해줘", "1000 나누기 8은?": one expression and nothing else."""
    asks = bool(_ASKS.search(t))
    said = _re(rf"^(?:{_HEAD_EN})").sub("", t.rstrip("? "))
    said = _re(r"^계산\s*(?:해\s*(?:줘|봐))?\s*:?\s*").sub("", said)
    said = re.sub(_TAIL_KO + r"$", "", said).strip(" =:")
    if not said or not _re(r"[-+*/×÷−xX]|곱하기|더하기|빼기|나누기|\b(?:times|plus|minus|divided|multiplied|over)\b").search(said):
        return None
    if not asks and _re(r"[A-Za-z가-힣]").search(arith.spelled(said)):
        return None
    if re.fullmatch(r"[\d\s./-]+", said) and re.fullmatch(r"\d+(?:[-./]\d+)+", said) and not asks:
        return None  # "010-1234-5678", "2026/12/25"
    if re.fullmatch(r"\d{2,4}(?:([-./])\d{1,4})(?:\1\d{1,4})+", said):
        return None
    try:
        tree = arith.parse(said)
    except arith.ParseError:
        return None
    if not arith.is_sum(tree):
        return None
    return _result(t, arith.exact(tree))


def _by(t: str) -> Optional[Answer]:
    """"400을 4로 나누면 얼마야?", "3에 5를 곱하면"."""
    m = _full(rf"({_A}){_W}(?:\s?값)?\s*(?:을|를|에서|에|에다)?\s*({_A}){_W}\s*(?:으로|로|을|를)?\s*(나누|곱하|더하|빼)면{_TAIL_KO}", t)
    if not m:
        return None
    a, b = _amt(m.group(1)), _amt(m.group(2))
    return _result(t, {"나누": lambda: a / b, "곱하": lambda: a * b, "더하": lambda: a + b, "빼": lambda: a - b}[m.group(3)]())


_READERS: List[Callable[[str], Optional[Answer]]] = [_dates, _exchange, _units, _vat, _percent, _split, _average, _rates, _by, _plain]


def answer(text: str, lang: str, readers: Optional[List[Callable[[str], Optional[Answer]]]] = None) -> Optional[str]:
    """The answer to a sum said in full, a sentence that says what is missing, or None when `text` is something else."""
    t = " ".join(text.lower().split()).strip().rstrip("?？.! ")
    if not t or len(text) > MAX_CHARS or not _re(r"\d|오늘|내일|모레|어제|다음 ?주|이번 ?주|지난 ?주|[다이]음 ?달|번 ?달|까지|언제|요일|roman|로마|아라비아|몇 ?시|now|today|tomorrow|next|this|last|until|till|when").search(t):
        return None
    ko = i18n.template_lang(lang) == "ko"
    _kept.value = None
    asked = t + ("?" if _re(r"[?？]").search(text) else "")
    for read in readers or _READERS:
        try:
            got = read(asked if read is _plain else t)
        except NeedsFact as e:
            got = e.said
        except ZeroDivisionError:
            got = Answer("0으로 나누게 되어 값을 구할 수 없습니다. 나누는 수를 확인해 주세요.", "That divides by zero, so there is no value. Please check the number it is divided by.")
        except (ValueError, OverflowError) as e:  # a day that does not exist, a number too large
            _log.info("%s: %s", read.__name__, e)
            continue
        if got is not None:
            _log.info("%s: %s", read.__name__.strip("_"), got.en)
            return got.ko if ko else got.en
    return None
