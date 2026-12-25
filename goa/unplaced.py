"""What a message says that the work has no place for, or says in another measure than the work takes.

`prepare` runs once on every offline message, before anything reads its numbers: number words become digits
(`numerals.digits`), and an hourly wage becomes the monthly base pay a payslip is worked out from. `strangers` finds the
amounts of a name the work does not know ("배송비 3000원", "거치 3년"), so that they are neither taken for a value it does
know nor passed over in silence."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, List, NamedTuple, Sequence, Set, Tuple

from . import i18n, log, numerals

_log = log.get("unplaced")

MONTH_HOURS = 209     # paid hours of a month of 40-hour weeks, the weekly paid holiday included
_NUM = r"\d[\d,]*(?:\.\d+)?"
_WAGE = re.compile(rf"(?P<name>시급|시간당(?:\s?(?:급여|임금))?|hourly (?:wage|pay|rate))(?P<josa>\s*(?:은|는|이|을|를|:|=|of|is|to|at)?\s*)₩?(?P<n>{_NUM})\s?(?P<k>천|만|k\b)?\s?(?P<won>원|won\b)?"
                   rf"|₩?(?P<n2>{_NUM})\s?(?:won )?(?:per|an|/) ?hour\b", re.IGNORECASE)
_WEEK = re.compile(rf"(?:일주일에|한 주에|매주|주당|주)\s?(?P<n>{_NUM})\s?시간(?:\s?(?:근무|일함|일하고|씩))?|(?P<n2>{_NUM})\s?hours? (?:a|per) week(?:ly)?|(?P<n3>{_NUM})[- ]hour week", re.IGNORECASE)


class Prepared(NamedTuple):
    text: str
    notices: List[str]


def _month_hours(week: float) -> int:
    """Paid hours of a month: the weekly hours and, from 15 hours on, a paid day of them, over 365/7/12 weeks."""
    if week >= 40:
        return MONTH_HOURS
    return round(week * (1.2 if week >= 15 else 1) * 365 / 7 / 12)


def prepare(text: str, lang: str, pays: Callable[[str], bool]) -> Prepared:
    """`text` as the readers after this take it, and what the answer has to say about it. `pays` tells whether the
    message is about a payslip."""
    out = numerals.digits(text)
    wage = _WAGE.search(out)
    if not wage or re.search(r"얼마|몇|how much|what", out, re.IGNORECASE) or not pays(out):
        return Prepared(out, [])
    ko = i18n.template_lang(lang) == "ko"
    n = float((wage.group("n") or wage.group("n2")).replace(",", "")) * {"천": 1000, "만": 10000, "k": 1000}.get((wage.group("k") or "").lower(), 1)
    week = _WEEK.search(out)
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
    return Prepared(out, [note])


_CUT = re.compile(r",(?!\d{3}(?!\d))|[;\n]|(?<=\s)(?:그리고|및|and|with|plus)(?=\s)|(?<=[가-힣])(?:하고|이고)(?=\s)|[:：]")
_GIVES = re.compile(rf"^\s*(?P<name>[^\d,:;=?？]{{1,24}}?)\s*(?:은|는|이|가|을|를|:|=|\bis\b|\bof\b)?\s*[₩$]?(?P<num>{_NUM}\s?(?:천만|백만|십만|만|천|억|k\b|m\b)?)"
                    r"\s?(?P<unit>%p?|퍼센트|[가-힣]{1,2}|won\b|years?\b|months?\b|days?\b|hours?\b|percent\b)?\s*(?:으로|로|짜리|이고|입니다|이야|야|씩|추가|포함|별도|도)?\s*[.!。]?\s*$", re.IGNORECASE)
_GIVES_EN = re.compile(rf"^\s*[₩$]?(?P<num>{_NUM}\s?(?:k\b|m\b)?)\s?(?P<unit>won\b|percent\b|%)?\s*(?:of |for )?(?P<name>[a-z][a-z ]{{2,24}}?)\s*[.!]?\s*$", re.IGNORECASE)
_LEAD = re.compile(r"^(?:추가|별도|그리고|또|a|an|the|plus|and|with)\s+", re.IGNORECASE)
_NO_NAME = re.compile(r"(?:아니|아냐|그럼|그러면|말고|대신|약|총|각|매|제|만약|혹시|약간|에서|까지|부터|보다|으로|으면|이면|no|not|about|around|only|just|to|at|by|for|from|maybe|make|change|it|instead)$", re.IGNORECASE)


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
