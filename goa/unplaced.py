"""What a message says that the work has no place for, or says in another measure than the work takes.

`prepare` runs once on every offline message, before anything reads its numbers: number words become digits
(`numerals.digits`), and an hourly wage becomes the monthly base pay a payslip is worked out from. `strangers` finds the
amounts of a name the work does not know ("배송비 3000원", "거치 3년"), so that they are neither taken for a value it does
know nor passed over in silence."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, List, NamedTuple, Sequence, Set, Tuple

from . import i18n, log, numerals
from .patterns import lazy

_log = log.get("unplaced")

MAX_WON = 10 ** 15
MONTH_HOURS = 209     # paid hours of a month of 40-hour weeks, the weekly paid holiday included
_NUM = r"\d[\d,]{0,39}(?:\.\d{1,20})?"   # bounded, and begun only where a number begins: 20,000 digits took two seconds
_WAGE = lazy(rf"(?P<name>시급|시간당(?:\s?(?:급여|임금))?|hourly (?:wage|pay|rate))(?P<josa>\s*(?:은|는|이|을|를|:|=|of|is|to|at)?\s*)₩?(?P<n>{_NUM})\s?(?P<k>천|만|k\b)?\s?(?P<won>원|won\b)?"
                   rf"|(?<!\d)₩?(?P<n2>{_NUM})\s?(?:won )?(?:per|an|/) ?hour\b", re.IGNORECASE)
_WEEK = lazy(rf"(?:일주일에|한 주에|매주|주당|주)\s?(?P<n>{_NUM})\s?시간(?:\s?(?:근무|일함|일하고|씩))?|(?<!\d)(?P<n2>{_NUM})\s?hours? (?:a|per) week(?:ly)?|(?<!\d)(?P<n3>{_NUM})[- ]hour week", re.IGNORECASE)

# "하루 8시간, 22일": the hours of a month, said by the day
_DAYS = lazy(rf"(?:하루(?:에)?|일일|매일)\s?(?P<h>{_NUM})\s?시간(?:씩|\s?근무)?[\s,]{{1,4}}(?:한 ?달에?\s?|월\s?)?(?P<d>{_NUM})\s?일(?:\s?(?:근무|일함|일하고|일하면))?|(?<!\d)(?P<h2>{_NUM})\s?hours? (?:a|per) day,?\s(?:for )?(?P<d2>{_NUM})\s?days?(?: a month)?", re.IGNORECASE)


class Prepared(NamedTuple):
    text: str
    notices: List[str]


def _month_hours(week: float) -> int:
    """Paid hours of a month: the weekly hours and, from 15 hours on, a paid day of them, over 365/7/12 weeks."""
    if week >= 40:
        return MONTH_HOURS
    return round(week * (1.2 if week >= 15 else 1) * 365 / 7 / 12)


_FOREIGN = {"달러": "달러", "불": "달러", "유로": "유로", "엔": "엔", "위안": "위안", "파운드": "파운드", "dollar": "달러", "usd": "달러", "euro": "유로", "eur": "유로",
            "yen": "엔", "jpy": "엔", "yuan": "위안", "cny": "위안", "pound": "파운드", "gbp": "파운드", "$": "달러", "€": "유로", "£": "파운드", "¥": "엔"}
MONEY = r"달러|불(?![가-힣]{2})|유로|엔(?![가-힣]{2})|위안|파운드|dollars?\b|usd\b|euros?\b|eur\b|yen\b|jpy\b|yuan\b|cny\b|pounds?\b|gbp\b"
_RATE = lazy(rf"(?:환율(?:은|이|을|를|:)?|\bexchange rate(?: is| of|:)?)\s*(?:1\s?(?:{MONEY})\s?(?:에|당|는|은|=|per|is)?\s*)?₩?(?P<n>{_NUM})\s?(?:원|won\b)?(?:이야|야|이고|인데|으로|로|이면|일 ?때|기준|에)?[\s,.]*"
             rf"|(?:1\s?(?:{MONEY})\s?(?:에|당|는|은|=)\s*)(?P<n2>{_NUM})\s?원(?:이야|이고|인데|으로|이면|일 ?때|기준)?[\s,.]*"
             rf"|\bat (?P<n3>{_NUM}) won (?:per|a|to the) (?:{MONEY})[\s,.]*", re.IGNORECASE)
_ABROAD = lazy(rf"(?P<s>[$€£¥])\s?(?P<n>{_NUM})\s?(?P<k>천|만|k\b)?|(?<!\d)(?P<n2>{_NUM})\s?(?P<k2>천|만|k\b)?\s?(?P<c>{MONEY})", re.IGNORECASE)


def rate_in(text: str) -> Tuple[float, str]:
    """(won for one of another currency, the message without the words that say it) when `text` gives an exchange rate; 0 when not."""
    m = _RATE.search(text)
    if not m:
        return 0.0, text
    return float((m.group("n") or m.group("n2") or m.group("n3")).replace(",", "")), text[:m.start()] + " " + text[m.end():]


def currency(word: str) -> str:
    """The Korean name of a currency a message calls "$", "USD" or "불"."""
    word = word.lower()
    return _FOREIGN.get(word) or _FOREIGN.get(word.rstrip("s"), "")


def _in_won(text: str, ko: bool) -> Tuple[str, List[str]]:
    """Amounts of another currency in won, at the rate the message gives, and never the rate itself as an amount. A question
    ("100달러는 몇 원이야? 환율 1400원") is left to what answers it."""
    if re.search(r"[?？]|얼마|몇|바꾸면|환산|환율 ?계산|환전|how much|convert", text, re.IGNORECASE):
        return text, []
    rate, left = rate_in(text)
    if not rate or not _ABROAD.search(left):
        return text, []
    notes: List[str] = []

    def won(m: "re.Match[str]") -> str:
        n = float((m.group("n") or m.group("n2")).replace(",", "")) * {"천": 1000, "만": 10000, "k": 1000}.get((m.group("k") or m.group("k2") or "").lower(), 1)
        each = rate / 100 if currency(m.group("s") or m.group("c")) == "엔" and rate >= 100 else rate   # quoted for a hundred yen
        if not n * each <= MAX_WON:
            return m.group()  # said as it is: the reader of the value refuses it
        name, out = currency(m.group("s") or m.group("c")), i18n.number(round(n * each))
        en = {"달러": "dollars", "유로": "euros", "엔": "yen", "위안": "yuan", "파운드": "pounds"}[name]
        notes.append(f"{i18n.number(n)}{i18n.josa(name, '은/는')} 말씀하신 환율 {i18n.number(rate)}원으로 {out}원입니다." if ko else
                     f"{i18n.number(n)} {en} is {out} won at the rate of {i18n.number(rate)} you gave.")
        return out + ("원" if re.search(r"[가-힣]", text) else " won") + (" " if re.match(r"[a-z]|\s[a-z]", left[m.end():], re.IGNORECASE) else "")

    return " ".join(_ABROAD.sub(won, left).split()), notes


# "수량을 8에서 12로 바꿔줘", "change the quantity from 8 to 12": what it was is no value to read
_FROM_KO = lazy(r"(?<![\d.,월~-])\d[\d,.]{0,15}\s?(?:천만|백만|십만|만|천|억)?\s?(?:개월|시간|원|개|명|장|대|권|%|년|일)?에서\s{1,3}(?=\d[^\n?？]{0,16}?(?:으로|로)\s{0,3}(?:바꿔|바꾸|변경|수정|고쳐|정정))")
_FROM_EN = lazy(r"(?P<head>\b(?:change|update|set|move|raise|lower|increase|reduce) (?:the |my )?[a-z][a-z ]{1,30}?) from [₩$€]?\d[\d,.]{0,15}%?(?: (?!to\b)[a-z]{1,8})? to\b", re.IGNORECASE)
CODES = {"달러": "USD", "유로": "EUR", "엔": "JPY", "위안": "CNY", "파운드": "GBP"}


def _abroad(text: str, keeps: Callable[[str, bool], bool]) -> str:
    """"단가 15달러" of work that keeps a currency of its own: the amounts as they are, and the currency beside them. With
    amounts of two currencies, or a question, the text stays: nothing is changed into another currency without a rate."""
    found = list(_ABROAD.finditer(text))
    won = bool(re.search(r"\d\s?(?:천|만|억)?\s?(?:원|won\b|krw\b)|₩", text, re.IGNORECASE))
    names = {currency(m.group("s") or m.group("c")) for m in found}
    if len(names) > 1 or bool(names) == won or rate_in(text)[0] or not keeps(text, won):
        return text
    if won:
        return text + " (통화 KRW)"
    ko = re.search(r"[가-힣]", text)

    def plain(m: "re.Match[str]") -> str:
        n = m.group("n") or m.group("n2")
        k = m.group("k") or m.group("k2") or ""
        if k.lower() == "k":
            n, k = i18n.number(float(n.replace(",", "")) * 1000), ""
        return n + k + ("원" if ko else " won") + (" " if m.group()[-1:].isspace() else "")
    return _ABROAD.sub(plain, text) + f" (통화 {CODES[names.pop()]})"


_MAN_LEFT_OUT = lazy(r"(\d)억 ?(\d{2,4}|\d,\d{3})(?=\s|$)(?!\s?(?:원|만|천))")   # "대출 1억 5000 30년": 5,000 is of 만


def prepare(text: str, lang: str, pays: Callable[[str, int], bool], keeps: Callable[[str, bool], bool] = lambda t, won: False) -> Prepared:
    """`text` as the readers after this take it, and what the answer has to say about it. `pays` tells whether
    the wage at a place of the message is of a payslip."""
    ko = i18n.template_lang(lang) == "ko"
    out, notes = _MAN_LEFT_OUT.sub(r"\1억 \2만", numerals.digits(text)), []
    for said in numerals.dotted(text)[:3]:
        meant = said.replace(".", ",")
        notes.append(f"‘{said}’은 {meant}원으로 읽었습니다." if ko else f"I read “{said}” as {meant} won.")
    out, more = _in_won(out, ko)
    notes += more
    out = _FROM_KO.sub("", _FROM_EN.sub(r"\g<head> to", out))
    out = _abroad(out, keeps)
    wage = _WAGE.search(out)
    if not wage or not pays(out, wage.start()):
        return Prepared(out, notes)
    week, by_day = _WEEK.search(out), _DAYS.search(out)
    if not week and not by_day and re.search(r"얼마|몇|how much|what", out, re.IGNORECASE):
        return Prepared(out, notes)
    n = float((wage.group("n") or wage.group("n2")).replace(",", "")) * {"천": 1000, "만": 10000, "k": 1000}.get((wage.group("k") or "").lower(), 1)
    if not n <= MAX_WON:
        return Prepared(out, notes)
    if by_day:
        h, d = (float(x.replace(",", "")) for x in (by_day.group("h") or by_day.group("h2"), by_day.group("d") or by_day.group("d2")))
        if not (0 < h <= 24 and 0 < d <= 31):
            return Prepared(out, notes)
        return _by_day(out, wage, by_day, n, h, d, notes, ko)
    hours = float(next(g for g in week.groups() if g).replace(",", "")) if week else 40.0
    month = _month_hours(hours)
    base = round(n * month)
    if week:
        out = out[:week.start()] + " " * (week.end() - week.start()) + out[week.end():]
    out = out[:wage.start()] + (f"기본급{wage.group('josa') or ' '}{base}원" if re.search(r"[가-힣]", out) else
                                f"base pay{wage.group('josa') or ' '}{base} won") + out[wage.end():]
    out = re.sub(r"(?:\s*,)+(\s*,|\s*$)", r"\1", out)
    said, pay, at = i18n.number(round(n, 2)), i18n.number(base), i18n.number(round(hours, 2))
    _log.info("an hourly wage of %s is read as a base pay of %s over %d hours a month", said, pay, month)
    if ko:
        note = f"시급 {said}원은 주 {at}시간 근무로 보고 월 {month}시간" + ("(주휴시간 포함)" if hours >= 15 else "") + f"을 곱해 기본급 {pay}원으로 계산했습니다."
        if hours > 40:
            note += " 주 40시간을 넘는 시간은 넣지 않았으니 ‘연장 근무 10시간’처럼 알려 주세요."
    else:
        note = f"I took {said} won an hour over {month} paid hours a month ({at} hours a week) as a base pay of {pay} won."
        if hours > 40:
            note += " Hours over 40 a week are not in it: tell me the overtime hours."
    return Prepared(out, [*notes, note])


def _by_day(out: str, wage: "re.Match[str]", days: "re.Match[str]", n: float, h: float, d: float, notes: List[str], ko: bool) -> Prepared:
    """The base pay of so many hours a day for so many days of a month, without the paid holiday of a week."""
    base, hours = round(n * h * d), i18n.number(round(h * d, 2))
    out = out[:days.start()] + " " * (days.end() - days.start()) + out[days.end():]
    korean = re.search(r"[가-힣]", out)
    out = out[:wage.start()] + (f"기본급{wage.group('josa') or ' '}{base}원" if korean else f"base pay{wage.group('josa') or ' '}{base} won") + out[wage.end():]
    out = re.sub(r"(?:\s*,)+(\s*,|\s*$)", r"\1", out)
    said, pay = i18n.number(round(n, 2)), i18n.number(base)
    _log.info("an hourly wage of %s is read as a base pay of %s over %s hours", said, pay, hours)
    note = (f"시급 {said}원에 하루 {h:g}시간씩 {d:g}일, 모두 {hours}시간을 곱해 기본급 {pay}원으로 계산했습니다. 주휴수당은 넣지 않았습니다." if ko else
            f"I took {said} won an hour for {h:g} hours a day over {d:g} days, {hours} hours in all, as a base pay of {pay} won, with no paid weekly holiday in it.")
    return Prepared(out, [*notes, note])


_CUT = lazy(r",(?!\d{3}(?!\d))|[;\n]|(?<=\s)(?:그리고|및|and|with|plus)(?=\s)|(?<=[가-힣])(?:하고|이고)(?=\s)|[:：]")
_GIVES = lazy(rf"^\s*(?P<name>[^\d,:;=?？]{{1,24}}?)\s*(?:은|는|이|가|을|를|:|=|\bis\b|\bof\b)?\s*[₩$]?(?P<num>{_NUM}\s?(?:천만|백만|십만|만|천|억|k\b|m\b)?)"
                    r"\s?(?P<unit>%p?|퍼센트|[가-힣]{1,2}|won\b|years?\b|months?\b|days?\b|hours?\b|percent\b)?\s*(?:으로|로|짜리|이고|입니다|이야|야|씩|추가|포함|별도|도)?\s*[.!。]?\s*$", re.IGNORECASE)
_GIVES_EN = lazy(rf"^\s*[₩$]?(?P<num>{_NUM}\s?(?:k\b|m\b)?)\s?(?P<unit>won\b|percent\b|%)?\s*(?:of |for )?(?P<name>[a-z][a-z ]{{2,24}}?)\s*[.!]?\s*$", re.IGNORECASE)
_LEAD = lazy(r"^(?:추가|별도|그리고|또|a|an|the|plus|and|with)\s+", re.IGNORECASE)
_NO_NAME = lazy(r"(?:아니|아냐|그럼|그러면|말고|대신|약|총|각|매|제|만약|혹시|약간|에서|까지|부터|보다|으로|으면|이면|no|not|about|around|only|just|to|at|by|for|from|over|maybe|make|change|it|instead)$", re.IGNORECASE)


class Stranger(NamedTuple):
    start: int
    end: int
    said: str       # "배송비 3000원"


def strangers(t: str, known: Iterable[str], read: Callable[[str], Set[str]]) -> List[Stranger]:
    """The parts of `t` that give a value to a name the work does not know and take nothing away from it: `read` tells
    which inputs a text sets, and a part is only left out when all of them are still set without it."""
    if not re.search(r"\d", t) or len(t) > 1000:
        return []
    words = [w for w in known if len(w) > 1 or not w.isascii()]
    spots = [0] + [m.end() for m in _CUT.finditer(t)] + [len(t)]
    out: List[Stranger] = []
    all_ = None
    for a, b in zip(spots, spots[1:]):
        part = re.sub(_CUT.pattern + "$", "", t[a:b])
        part = re.sub(r"\s+", " ", part)
        m = _GIVES.match(part) or _GIVES_EN.match(part)
        if not m:
            continue
        name = _LEAD.sub("", m.group("name").strip())
        if len(name) < 2 or _NO_NAME.search(name) or any(w in name if not w.isascii() else re.search(rf"\b{re.escape(w)}\b", name) for w in words):
            continue
        without = t[:a] + " " * (b - a) + t[b:]
        all_ = all_ if all_ is not None else read(t)
        if all_ <= read(without):
            out.append(Stranger(a, a + len(part), part.strip().rstrip(".!")))
    return out
