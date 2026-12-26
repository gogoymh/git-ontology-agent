"""Everyday wording of work GOA knows, written as the sentence its readers know.

    월 50만원씩 3년 저축하면 얼마야?      -> 적금 계산: 매달 500000원, 36개월
    세후 350만원이 되려면?               -> 실수령액을 3500000원으로 맞추려면 기본급이 얼마여야 해?
    연비가 15면?                       -> 주유량이 30L면? (the distance there is over 15)
    what if I give 5% off and sell 40? -> what if I give 5% off and sell 40 units?

Only the whole of a sentence is rewritten, and only one whose meaning the words settle; anything else comes back as it was
sent. What the user wrote stays in the history as it is."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List

from . import arith, i18n, inquiry, log, numerals
from .intake import Message, whole
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent

_log = log.get("phrased")
MAX_CHARS = 160
_N = rf"[₩$]?(?:{arith.AMOUNT})"
_SAVES = lazy(r"저축|적금|저금|(?<![가-힣])모(?:으면|을|아)|\b(?:sav(?:e|ing|ings)|put(?:ting)? (?:away|aside|by)|installment savings)\b")
_MONTHLY = lazy(rf"(?:매월|매달|다달이|(?:한|1) ?달에|(?<![가-힣\d])월)\s*(?P<ko>{_N})\s?원?\s*(?:씩)?|(?P<en>{_N})\s?(?:won|krw)?\s*(?:a|per|each|every) month\b", re.IGNORECASE)
_SPAN = lazy(r"(?<![\d.])(?P<n>\d{1,3})\s?(?P<u>년|개월|달|years?|months?)(?:\s?(?:동안|간))?", re.IGNORECASE)
_RATE = lazy(r"(?:연\s*(?:이율|이자|금리)?\s*)?(?<![\d.])(?P<r>\d{1,2}(?:\.\d{1,3})?)\s?(?:%|퍼센트|프로|percent)", re.IGNORECASE)
_NET = lazy(r"세후|실수령액?|실 ?수령|손에 ?쥐|\b(?:take[- ]?home|net pay|after tax)\b")
_NEEDS = lazy(r"(?:받|되|하|가져가|만들|맞추|쥐)(?:으)?려면|\b(?:to (?:get|take home|have|end up with|make|net|reach)|need)\b")
_ECONOMY = lazy(r"^(?P<a>\W*(?:그럼\s*|만약\s*)?연비(?:가|를|는)?\s*)(?P<n>\d{1,3}(?:\.\d{1,2})?)(?P<b>\s*(?:이?면|이?라면|(?:으)?로|이야|야).*)$")
_SELLS = lazy(r"\b(?P<v>sell|sold|order|buy|ship) (?P<n>\d{1,9})(?=\s*(?:[?.!,]|$|and\b|instead\b|at\b))")


def full(a: "Agent", text: str) -> str:
    """`text` as the sentence the readers know, or as it is."""
    if len(text) > MAX_CHARS or "\n" in text or not re.search(r"\d|만", text):
        return text
    t = numerals.plain(" ".join(text.split()))
    jobs = a._jobs()
    got = _saving(t) or _shared(t) or _net(t, jobs) or _economy(t, jobs, a._notices) or _sells(t, jobs)
    if not got or got == text:
        return text
    _log.info("%r is read as %r", str(text), got)
    return Message(got, whole(text), getattr(text, "redacted", False))


def _won(said: str) -> str:
    return i18n.number(arith.amount(re.search(arith.AMOUNT, said, re.IGNORECASE).group())).replace(",", "")  # type: ignore[union-attr]


def _saving(t: str) -> str:
    """Money put by every month is an installment plan: the amount is what goes in each month, never one deposit."""
    low = t.lower()
    m, span = _MONTHLY.search(low), _SPAN.search(low)
    if not m or not span or not _SAVES.search(low) or re.search(r"바꿔|변경|수정|올려|내려|달러|유로|[$]|\b(?:change|dollars?|euros?)\b", low):
        return ""
    rate = _RATE.search(low)
    left = low
    for x in (m, span, rate):
        left = left.replace(x.group(), " ", 1) if x else left
    if re.search(r"\d", left):
        return ""   # another number: what it is nobody can tell from here
    months = int(span.group("n")) * (12 if span.group("u").lower().startswith(("년", "year")) else 1)
    paid = _won(m.group("ko") or m.group("en"))
    if re.search(r"[가-힣]", t):
        return f"적금 계산: 매달 {paid}원, {months}개월" + (f", 연 이율 {rate.group('r')}%" if rate else "")
    return f"Installment savings: monthly deposit {paid}, {months} months" + (f", yearly rate {rate.group('r')}%" if rate else "")


_SETTLE = lazy(r"^\W*(?:정산|더치 ?페이|n빵)[^:：]{0,20}[:：]")
_PAID = lazy(rf"(?:^|[,.:：]|\s|고 )\s*(?P<who>[가-힣]{{2,4}}?)(?:이|가|은|는)\s+(?P<for>[가-힣][가-힣 ]{{0,12}}?)\s+(?P<n>{_N})\s?원?")
_NOTHING = lazy(r"(?P<who>[가-힣]{2,4}?)(?:이|가|은|는|도)\s*(?:돈을?\s*)?(?:아무것도\s*)?(?:안|못)\s*(?:냈|썼)[가-힣]*")
_HEADS = lazy(r"(?P<n>\d{1,2}|두|세|네|다섯)\s?(?:명|사람)(?:이서|이|으로|에서)?\s*(?:똑같이\s*)?(?:나누|나눠|n빵|정산)[가-힣]*(?:\s*(?:얼마|어떻게)[가-힣 ]*)?")


def _shared(t: str) -> str:
    """"정산: 민수가 저녁 6만원, 영희가 택시 2만원 냈어. 철수는 안 냈어": who paid, not what for, is who the bill is shared by."""
    head = _SETTLE.match(t)
    if not head:
        return ""
    body = t[head.end():]
    paid, none, heads = list(_PAID.finditer(" " + body)), [m.group("who") for m in _NOTHING.finditer(body)], _HEADS.search(body)
    left = _PAID.sub(" ", _HEADS.sub(" ", _NOTHING.sub(" ", " " + body)))
    if len(paid) + len(none) < 2 or not paid or re.sub(r"냈[가-힣]*|썼[가-힣]*|결제했[가-힣]*|나눠 ?(?:줘|주세요)|나누면|얼마[가-힣]*|그리고|[\s,.?!~]", "", left):
        return ""
    who = list(dict.fromkeys([m.group("who") for m in paid] + none))
    if heads and {"두": 2, "세": 3, "네": 4, "다섯": 5}.get(heads.group("n"), 0) != len(who) and heads.group("n") != str(len(who)):
        return ""   # somebody is not named: the list reader says so
    sums = {w: sum(float(_won(m.group("n"))) for m in paid if m.group("who") == w) for w in who}
    return "정산: " + ", ".join(f"{w} {sums[w]:.0f}원" for w in who) + " 냈어. 똑같이 나눠줘"


def _net(t: str, jobs: List[Any]) -> str:
    """The base pay that leaves an amount after tax. "세후" is what the payslip calls 실수령액."""
    job = next((j for j in jobs if j.skill.name.partition("@")[0] == "payroll"), None)
    low = t.lower()
    amounts = re.findall(arith.AMOUNT, low, re.IGNORECASE)
    if job is None or len(amounts) != 1 or not _NET.search(low) or not _NEEDS.search(low):
        return ""
    if re.search(r"[가-힣]", t):
        return f"실수령액을 {_won(amounts[0])}원으로 맞추려면 기본급이 얼마여야 해?"
    return f"what should the base pay be to make the net pay {_won(amounts[0])}?"


def _economy(t: str, jobs: List[Any], notes: List[str]) -> str:
    m = _ECONOMY.match(t)
    if not m or not any(j.skill.name == "fuel" for j in jobs):
        return ""
    # what the work holds is the fuel used: over the distance there is, that is what the economy says
    km = next((c.value for j in jobs if j.skill.name == "fuel" for c in [inquiry.done(j).get("fuel.distance")] if c is not None), None)
    if not km or not float(m.group("n")) or "[" in str(km):
        return ""
    used = i18n.number(round(km / float(m.group("n")), 2)).replace(",", "")
    notes.append(f"연비 {m.group('n')}km/L이면 {i18n.number(km)}km에 {used}L를 쓰는 것으로 계산했습니다.")
    rest = re.sub(r"^\s*(?:이?면|이?라면)", "면", m.group("b"))
    return f"주유량이 {used}리터{rest}" if re.search(r"[가-힣]", rest[1:]) else f"주유량이 {used}리터면 주유비는?" if rest.startswith("면") else ""


def _sells(t: str, jobs: List[Any]) -> str:
    """"sell 40": as many as are sold, when the work there counts units."""
    if not any("units" in i.get("keywords", ()) for j in jobs for i in getattr(j.skill, "inputs", ())):
        return ""
    out = _SELLS.sub(lambda m: f"{m.group('v')} {m.group('n')} units", t)
    return out if out != t else ""


__all__ = ["full"]
