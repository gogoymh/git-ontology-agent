"""Whether prose a model wrote says only what is stored.

`trouble` reads the amounts, rates, dates and long numbers of an answer and looks for each in what it may stand on: the
facts it was written from, the requests as sent, and the stored values. "46만 원", "₩460,000" and "사십육만" are one value,
and so are "2027-03-08", "3월 8일" and "3/8". List numbers, ordinals and small counts are free. A dump of the state, an empty
"None" and an answer in another language are no answers either."""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from .patterns import lazy

SMALL = 12             # a count up to this needs no ground: "두 가지", "3 steps"
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?"
_DATES = (
    (lazy(r"(?<![\d.])(\d{4})\s?[-./]\s?(\d{1,2})\s?[-./]\s?(\d{1,2})(?![\d])"), "ymd"),
    (lazy(r"(?:(\d{4})\s?년\s?)?(\d{1,2})\s?월\s?(\d{1,2})\s?일"), "ymd"),
    (lazy(rf"\b{_MONTH}\s(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s(\d{{4}}))?\b"), "Mdy"),
    (lazy(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH}(?:,?\s(\d{{4}}))?\b"), "dMy"),
    (lazy(r"(?<![\d/.])(\d{1,2})/(\d{1,2})(?![\d/])"), "md"),
)
_TIME = lazy(r"(?<![\d:])(\d{1,2}):(\d{2})(?!\d)")
# Numbers that say no value: "1. ", "2)", "두 번째", "3번", "R1", "req.2", and what is part of a name ("PRE-12", "utf8", "v2").
_FREE = (lazy(r"(?m)^\s*(?:[#>*\-|]\s*)*\d{1,3}[.)](?=\s)"), lazy(r"\d+\s?(?:번째|번(?!호|\s?호)|차(?![가-힣])|위(?![가-힣])|단계|st\b|nd\b|rd\b|th\b)"),
         lazy(r"\b(?:step|request|item|option|part|r|req\.?|no\.?|#)\s?#?\d{1,4}\b"), lazy(r"(?<![\w])[a-z_][a-z_\-/.]*\d[\w.\-]*"), lazy(r"\d+[a-z_]{4,}\w*|\d*[a-f]+\d[0-9a-f]{5,}"))
_ABOUT = lazy(r"(?:약|대략|거의|about|around|nearly|roughly|approximately|almost|over|under|~)\s*[₩$€£¥]?\s?$")
_MOVED = lazy(r"늘|줄|차이|더|덜|남|높|낮|증가|감소|절약|초과|부족|\b(?:more|less|up|down|increase|decrease|difference|left|over|under|save|short|higher|lower)")
_FENCE = lazy(r"^```(?:json|yaml|yml)?\s*\n(.*?)\n?```$", re.DOTALL)
_NOTHING = lazy(r"(?<![\w`'\"‘“])(?:None|null|undefined|NaN)(?![\w`'\"’”])")
_MONEY_OR_RATE = lazy(r"\s?(?:%|퍼센트|percent|원|won\b|krw|달러|usd|dollars?|유로|엔)")


class Seen(NamedTuple):
    numbers: List[Tuple[float, int, int]]                  # (value, start, end)
    dates: List[Tuple[Optional[int], int, int]]            # (year, month, day)
    times: Set[Tuple[int, int]]


def _read(text: str, free: bool = False) -> Seen:
    """The dates, times and numbers of `text`; with `free`, without the numbers that say no value."""
    from .specskill import _tokens

    t = text.lower()
    dates: List[Tuple[Optional[int], int, int]] = []

    def blank(m: "re.Match[str]") -> str:
        return " " * len(m.group())

    for pat, order in _DATES:
        def date(m: "re.Match[str]", order: str = order) -> str:
            g: Sequence[Any] = m.groups()
            y, mo, d = (g[0], g[1], g[2]) if order == "ymd" else (g[2], _MONTHS[g[0]], g[1]) if order == "Mdy" else \
                (g[2], _MONTHS[g[1]], g[0]) if order == "dMy" else (None, g[0], g[1])
            if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
                return m.group()
            dates.append((int(y) if y else None, int(mo), int(d)))
            return blank(m)
        t = pat.sub(date, t)
    times = {(int(m.group(1)), int(m.group(2))) for m in _TIME.finditer(t)}
    t = _TIME.sub(blank, t)
    if free:
        for pat in _FREE:
            t = pat.sub(blank, t)
    return Seen([(float(n.value), n.start, n.end) for n in _tokens(t) if n.value is not None], dates, times)


def _strings(x: Any) -> Iterable[str]:
    if isinstance(x, dict):
        for k, v in x.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(x, (list, tuple, set)):
        for v in x:
            yield from _strings(v)
    elif x is not None:
        yield str(x)


def _dump(text: str, ids: Iterable[str]) -> str:
    body = text.strip()
    m = _FENCE.match(body)
    inner = m.group(1).strip() if m else body
    if inner[:1] in "{[" and inner[-1:] in "}]":
        try:
            if isinstance(json.loads(inner), (dict, list)):
                return "it is JSON"
        except ValueError:
            pass
    for cid in ids:
        if "." in cid and cid in body and re.search(re.escape(cid) + r"\s*[=:]", body):
            return f"it lists the claim {cid}"
    return ""


def _foreign(text: str, lang: str, ground: str) -> bool:
    """Whether `text` is in another language than `lang`, Korean or English. What only repeats stored text is not."""
    said = re.sub(r"```.*?```|`[^`]*`|https?://\S+|[‘“\"'][^’”\"'\n]{0,400}[’”\"']", " ", text, flags=re.DOTALL)
    ko, latin = len(re.findall(r"[가-힣]", said)), len(re.findall(r"[a-zA-Z]", said))
    if lang[:2] == "ko":
        words = re.findall(r"[a-z]{2,}", said.lower())
        off = ko == 0 and len(words) >= 6 or ko * 8 < latin and latin > 200
    elif lang[:2] == "en":
        off = ko > latin and ko >= 8
        words = re.findall(r"[가-힣]{2,}", said)
    else:
        return False
    low = ground.lower()
    return off and sum(w in low for w in words) * 10 < 8 * max(1, len(words))


def _near(x: float, y: float, slack: float) -> bool:
    return abs(x - y) <= max(abs(y) * slack, 1e-9)


def _decimals(shown: str) -> int:
    m = re.search(r"\.(\d+)", shown)
    return len(m.group(1)) if m else 0


def trouble(text: str, facts: Any, more: Iterable[str] = (), lang: str = "", ids: Iterable[str] = ()) -> str:
    """Why `text` cannot be sent, in English, or "" when everything it says is grounded in `facts` and `more`."""
    more = list(more)
    ground = "\n".join([*_strings(facts), *more])
    why = _dump(text, ids)
    if why:
        return why
    if _NOTHING.search(text) and not _NOTHING.search(ground):
        return "it shows an empty value"
    if lang and _foreign(text, lang, ground):
        return f"it is not in the language {lang}"
    if not any(ch.isdigit() for ch in text) and not re.search(r"[일이삼사오육칠팔구십백천]\s?[만억천백십]", text):
        return ""
    said, held = _read(text, free=True), _read(ground)
    low = text.lower()
    for y, m, d in said.dates:
        if not any((m, d) == (m2, d2) and (y is None or y2 is None or y == y2) for y2, m2, d2 in held.dates) and not (
                y is None and re.search(rf"(?<!\d){m}/{d}(?!\d)", ground)):
            return f"the date {y or ''}-{m}-{d} is not stored"
    values = {n for n, _, _ in held.numbers} | {float(x) for y, m, d in held.dates for x in (y, m, d) if x}
    for h, mi in said.times:
        if (h, mi) not in held.times and (h + 12, mi) not in held.times and (h - 12, mi) not in held.times and not {float(h), float(mi)} <= values:
            return f"the time {h}:{mi:02d} is not stored"
    few = sorted(values)[:60]
    for n, start, end in said.numbers:
        rate_or_money = _MONEY_OR_RATE.match(low, end) is not None or re.search(r"[₩$€£¥]\s?$", low[max(0, start - 2):start]) is not None
        if n in values or n == int(n) and abs(n) <= SMALL and not rate_or_money:
            continue
        shown = low[start:end]
        half = 0.5 * 10 ** -_decimals(shown)
        if any(abs(n - v) <= half * 1.0001 for v in values if v != int(v)):   # rounded as an answer shows it
            continue
        rate = re.match(r"\s?(?:%|퍼센트|percent)", low[end:end + 9])
        if rate and any(_near(n / 100, v, 1e-6) for v in values) or any(_near(n, v / 100, 1e-9) for v in values if re.search(rf"(?<![\d.]){re.escape(f'{v:g}')}\s?%", ground)):
            continue
        if _ABOUT.search(low[max(0, start - 16):start]) and any(_near(n, v, 0.05) for v in values):
            continue
        if _MOVED.search(low[max(0, start - 30):end + 30]) and any(abs(abs(a - b) - n) <= half for a in few for b in few):
            continue
        return f"{shown.strip()} is not stored"
    return ""


__all__ = ["trouble"]
