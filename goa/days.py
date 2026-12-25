"""Days said in words: "다음 주 월요일", "3개월 뒤", "이번 달 말일", "크리스마스", "next Friday". Weeks start on Monday.

`iso` writes the ones it knows as 2027-01-04, so whatever reads a date reads these too."""
from __future__ import annotations

import calendar
import datetime
import re
from typing import Optional

from .patterns import lazy

_KO = "월화수목금토일"
_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WEEKS = {"지난": -1, "저번": -1, "이번": 0, "다음": 1, "담": 1, "다다음": 2, "last": -1, "this": 0, "next": 1}
_WEEKDAY = lazy(r"(?<![가-힣])(?P<w>다다음|다음|담|이번|지난|저번)\s?주\s?(?:의\s*)?(?P<d>[월화수목금토일])(?:요일)?(?![가-힣]*[월화수목금토일]요일)(?=\s|까지|부터|에|은|는|이|로|$|[,.?!])"
                r"|\b(?P<we>next|this|last) (?:week(?:['’]s)? (?:on )?)?(?P<de>monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\b(?P<de2>monday|tuesday|wednesday|thursday|friday|saturday|sunday) (?:of )?(?P<we2>next|this|last) week\b", re.IGNORECASE)
_MONTH_DAY = lazy(r"(?<![가-힣])(?P<w>다다음|다음|담|이번|지난|저번)\s?달\s?(?:의\s*)?(?:(?P<d>\d{1,2})\s?일|(?P<last>말일|마지막 ?날|말(?=\s|까지|에|은|이|$)))"
                  r"|(?<!\d)(?P<m>\d{1,2})월\s?(?:의\s*)?(?P<last2>말일|마지막 ?날|말(?=\s|까지|에|은|이|$))|\b(?:the )?(?P<last3>last day|end) of (?P<we>this|next|last) month\b", re.IGNORECASE)
_NEXT_WEEK = lazy(r"(?<![가-힣])다?다음 ?주(?=부터|\s*(?:에\s*)?시작)|\bnext week(?=\W*$)", re.IGNORECASE)   # its Monday
_WEEKS_ON = lazy(r"(?<!\d)(?P<n>\d{1,3})\s?주\s?(?:뒤|후)(?:의)?\s*(?P<d>[월화수목금토일])요일")
_FEASTS = {"크리스마스": (12, 25), "성탄절": (12, 25), "christmas": (12, 25), "새해": (1, 1), "신정": (1, 1), "new year's day": (1, 1), "new year": (1, 1), "삼일절": (3, 1),
           "어린이날": (5, 5), "현충일": (6, 6), "광복절": (8, 15), "개천절": (10, 3), "한글날": (10, 9), "발렌타인데이": (2, 14), "밸런타인데이": (2, 14), "valentine's day": (2, 14), "화이트데이": (3, 14),
           "핼러윈": (10, 31), "할로윈": (10, 31), "halloween": (10, 31), "어버이날": (5, 8), "스승의 날": (5, 15), "christmas eve": (12, 24), "크리스마스 이브": (12, 24)}
_FEAST = lazy(r"(?<![가-힣a-z])(?:" + "|".join(sorted((re.escape(x) for x in _FEASTS), key=len, reverse=True)) + r")(?![a-z])", re.IGNORECASE)
_MOVING = lazy(r"(?<![가-힣])(?:설날?|구정|추석|한가위|석가탄신일|부처님 ?오신 ?날|초복|중복|말복|단오)(?![가-힣]*장)|\b(?:easter|thanksgiving|lunar new year|chuseok)\b", re.IGNORECASE)


def month_end(year: int, month: int) -> datetime.date:
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def add_months(day: datetime.date, n: int) -> datetime.date:
    """The same day `n` months on, the last day of a month that has none such."""
    year, month = divmod(day.year * 12 + day.month - 1 + n, 12)
    return min(datetime.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1])), datetime.date.max)


def _weekday(m: "re.Match[str]", today: datetime.date) -> datetime.date:
    word = (m.group("w") or m.group("we") or m.group("we2")).lower()
    d = _KO.index(m.group("d")) if m.group("d") else _EN.index((m.group("de") or m.group("de2")).lower())
    return today + datetime.timedelta(_WEEKS[word] * 7 - today.weekday() + d)


def _month_day(m: "re.Match[str]", today: datetime.date) -> Optional[datetime.date]:
    if m.group("m"):
        if not 1 <= int(m.group("m")) <= 12:
            return None
        end = month_end(today.year, int(m.group("m")))
        return end if end >= today else month_end(today.year + 1, int(m.group("m")))
    first = add_months(today.replace(day=1), _WEEKS[(m.group("w") or m.group("we")).lower()])
    last = month_end(first.year, first.month)
    return last if not m.group("d") else first.replace(day=int(m.group("d"))) if 1 <= int(m.group("d")) <= last.day else None


def feast(name: str, today: datetime.date) -> datetime.date:
    """The next such day, today included."""
    month, day = _FEASTS[name.lower()]
    out = datetime.date(today.year, month, day)
    return out if out >= today else out.replace(year=today.year + 1)


def iso(text: str, today: Optional[datetime.date] = None, feasts: bool = False) -> str:
    """`text` with the days it calls by week, month or (`feasts`) by name written as a date."""
    now = today or datetime.date.today()
    put = lambda f: lambda m: (lambda d: d.isoformat() if d else m.group())(f(m, now))  # noqa: E731
    text = _NEXT_WEEK.sub(lambda m: (now + datetime.timedelta((2 if m.group().startswith("다다") else 1) * 7 - now.weekday())).isoformat(), text)
    text = _WEEKS_ON.sub(lambda m: (now + datetime.timedelta(int(m.group("n")) * 7 - now.weekday() + _KO.index(m.group("d")))).isoformat(), text)
    text = _MONTH_DAY.sub(put(_month_day), _WEEKDAY.sub(put(_weekday), text))
    return _FEAST.sub(lambda m: feast(m.group(), now).isoformat(), text) if feasts else text


def moving(text: str) -> str:
    """A feast of the moon calendar `text` names, whose date is not worked out here; "" when it names none."""
    m = _MOVING.search(text)
    return m.group() if m else ""


__all__ = ["add_months", "feast", "iso", "month_end", "moving"]
