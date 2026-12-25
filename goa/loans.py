"""Questions about a loan that its results do not hold: the balance after some years, the interest of one month, what equal
principal payments would be, and how much a monthly payment can borrow. Worked out from the stored conditions, never stored."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional

from . import arith, i18n, inquiry, log, notes
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("loans")

_LEFT = lazy(r"(?<!\d)(?P<n>\d{1,3})\s?(?P<u>년|개월|달|회)\s?(?:뒤|후|이 ?지나면|지나면|갚으면|갚고 ?나면|차)?.{0,12}?(?:남은|남는|잔여|남아)\s*(?:대출 ?)?(?:원금|금액|돈|빚|대출금|잔액)|(?<!\d)(?P<n2>\d{1,3})\s?(?P<u2>년|개월|달)\s?(?:뒤|후).{0,8}잔액"
             r"|\b(?:balance|principal|owe|left|remaining|remains)\b.{0,40}\b(?:after|in) (?P<en>\d{1,3}) (?P<eu>years?|months?)\b|\bafter (?P<en2>\d{1,3}) (?P<eu2>years?|months?)\b.{0,50}\b(?:balance|principal|owe|left|remain\w*)\b")
_BORROW = lazy(r"(?:매달|매월|한 ?달에|월)\s*(?P<ko>[\d][\d,.]*\s?(?:억|천만|백만|십만|만|천)?)\s?원?(?:씩|을|이면|까지)?.{0,20}?(?:갚|내|상환|낼).{0,16}?(?:얼마|몇).{0,8}(?:빌|대출)"
               r"|\bhow much can (?:i|we) borrow\b.{0,40}?[₩$]?(?P<en>\d[\d,.]*(?:\s?(?:million|thousand|k|m)\b)?)|\b(?:pay(?:ing)?|repay(?:ing)?) [₩$]?(?P<en2>\d[\d,.]*(?:\s?(?:million|thousand|k|m)\b)?).{0,40}\bhow much can (?:i|we) borrow\b")
_EVEN = lazy(r"원금 ?균등|\bequal[- ]principal\b")
_MONTH = lazy(r"(?:(?P<first>첫|처음|1)\s?(?:번째\s?)?(?:달|회|월)|(?P<n>\d{1,3})\s?(?:번째\s?(?:달|회)|회차|개월 ?차|번째)|(?P<last>마지막)\s?(?:달|회)).{0,10}?(?P<what>이자|원금|얼마|상환|납입|내|갚)|\b(?P<en_what>interest|principal|payment)\b.{0,24}\b(?P<en>first|last|\d{1,3}(?:st|nd|rd|th)) month\b|\b(?P<en2>first|last|\d{1,3}(?:st|nd|rd|th)) month(?:['’]s)? (?P<en_what2>interest|principal|payment)\b")


def _balance(p: float, r: float, pay: float, k: int) -> float:
    return p - pay * k if not r else p * (1 + r) ** k - pay * ((1 + r) ** k - 1) / r


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower()
    if len(t) > 160:
        return None
    left, borrow, even, month = _LEFT.search(t), _BORROW.search(t), _EVEN.search(t), _MONTH.search(t)
    if not (left or borrow or even or month) or not (inquiry._asks(t) or re.search("얼마", t)):
        return None
    job = next((j for j in a._jobs() if j.skill.name.partition("@")[0] == "loan"), None)
    if job is None:
        return None
    at = "@" + job.skill.name.partition("@")[2] if "@" in job.skill.name else ""
    state = inquiry._finish(job.skill, job.state.copy())
    held = [state.get(f"loan.{x}{at}") for x in ("amount", "rate", "years", "payment")]
    if any(c is None or not inquiry._number(c.value) for c in held):
        return None
    p, rate, years, pay = (float(c.value) for c in held)
    r, months = rate / 1200, int(round(years * 12))
    say = inquiry._Words(a.lang)
    won = lambda x: i18n.number(int(round(x)))  # noqa: E731
    basis = say(f"대출금 {won(p)}, 금리 {i18n.number(held[1].value)}%, {i18n.number(held[2].value)}년 기준", f"for {won(p)} at {i18n.number(held[1].value)}% over {i18n.number(held[2].value)} years")
    said = ""
    if left:
        g = left.groupdict()
        count, unit = int(g["n"] or g["n2"] or g["en"] or g["en2"]), g["u"] or g["u2"] or g["eu"] or g["eu2"]
        k = count * 12 if unit in ("년",) or unit.startswith("year") else count
        if k >= months:
            said = say(f"{months}개월이면 모두 갚아 남는 원금이 없습니다({basis}).", f"It is paid off after {months} months, so nothing is left ({basis}).")
        else:
            rest = _balance(p, r, pay, k)
            said = say(f"{k}개월을 갚은 뒤 남은 원금은 {won(rest)}원입니다. 그때까지 갚은 원금은 {won(p - rest)}원입니다({basis}).", f"After {k} payments {won(rest)} of the principal is left, and {won(p - rest)} is paid back ({basis}).")
    elif borrow:
        g = borrow.groupdict()
        try:
            x = float(arith.amount((g["ko"] or g["en"] or g["en2"]).strip().rstrip(".,")))
        except arith.ParseError:
            return None
        most = x * months if not r else x * (1 - (1 + r) ** -months) / r
        said = say(f"매달 {won(x)}원씩 갚으면 {won(int(most))}원까지 빌릴 수 있습니다(금리 {i18n.number(held[1].value)}%, {i18n.number(held[2].value)}년 원리금균등 기준).",
                   f"Paying {won(x)} a month you can borrow up to {won(int(most))} (at {i18n.number(held[1].value)}% over {i18n.number(held[2].value)} years, equal payments).")
    elif even:
        part = p / months
        said = say(f"원금균등이면 첫 달에 {won(part + p * r)}원을 냅니다. 매달 원금 {won(part)}원에 남은 원금의 이자를 더해 마지막 달에는 {won(part + part * r)}원입니다. 총 이자는 {won(p * r * (months + 1) / 2)}원입니다({basis}).",
                   f"With equal principal the first payment is {won(part + p * r)}: {won(part)} of principal plus interest on what is left, down to {won(part + part * r)} in the last month. Total interest is {won(p * r * (months + 1) / 2)} ({basis}).")
    elif month:
        g = month.groupdict()
        which = g["en"] or g["en2"] or ""
        k = months if g["last"] or which == "last" else int(g["n"]) if g["n"] else int(re.sub(r"\D", "", which) or 1)
        if not 1 <= k <= months:
            said = say(f"{months}번 갚는 대출이라 {k}번째 달은 없습니다.", f"There are {months} payments, so there is no month {k}.")
        else:
            interest = _balance(p, r, pay, k - 1) * r
            said = say(f"{k}번째 달에 내는 {won(pay)}원 가운데 이자는 {won(interest)}원, 원금은 {won(pay - interest)}원입니다({basis}).", f"Of the {won(pay)} paid in month {k}, {won(interest)} is interest and {won(pay - interest)} is principal ({basis}).")
    _log.info("req.%d asks about the loan: worked out, nothing stored", n)
    return notes.tell(a, text, n, "loan", said + say(" 저장된 값은 그대로입니다.", " Nothing stored was changed."), job.ref)


__all__ = ["answer"]
