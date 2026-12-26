"""Sums over what the user told: "예산은 500만원이야" · "120만원 썼어" · "얼마 남았어?", "1인당 매출은?", "언제 끝나?", and all of it at once.

Each amount spent is a claim of its own (`fact.<n>`, labelled "쓴 돈"), so its request stays known. A result names the facts it was
made from and is never stored."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from . import arith, changed, days, i18n, log, notes, numerals
from .lists import ListSkill
from .ontology import ASSUMPTION, Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from . import inquiry
    from .agent import Agent, Answer

_log = log.get("tally")
PREFIX = "fact."
_SPENT_LABEL = ("쓴 돈", "spent")
_BUDGET = lazy(r"예산|한도|용돈|\b(?:budget|allowance|limit)\b", re.IGNORECASE)
_HEADS = lazy(r"직원|인원|팀원|사원|회원|학생|사람|구성원|\b(?:employees?|staff|headcount|people|members?|team size|students?)\b", re.IGNORECASE)
_SPENT = lazy(rf"^\W*(?:(?:방금|오늘|어제|그리고|또|벌써|지금까지)\s+)*(?:(?P<what>[^\d,]{{1,20}}?)(?:에|로|으로)?\s+)?(?P<n>{arith.AMOUNT})\s?원?(?:을|를)?\s*(?:더\s*|또\s*|추가로\s*)?(?:썼|사용했|지출했|결제했|나갔|집행했)(?:어|다|음|습니다|어요|지)?(?:요)?\W*$"
              rf"|^\W*(?:and |also |then )*(?:we|i)(?:['’]ve| have)?(?: also| already)? (?:spent|used|paid)(?: another)? [₩$]?(?P<en>{arith.AMOUNT})(?: won| more)*(?: (?:on|for) (?P<on>[a-z ]{{2,20}}))?(?: too| as well)?\W*$", re.IGNORECASE)
_LEFT = lazy(r"^\W*(?:그럼|그러면|이제|지금)?\s*(?:예산(?:은|이|에서)?\s*)?(?:이제\s*)?(?:얼마(?:나|가)?\s*남|남은\s?(?:예산|돈|금액)|잔액|예산\s?얼마나?\s*남)[가-힣 ]*\W*$|^\W*(?:so )?how much (?:budget |money )?(?:is|do (?:we|i) have|remains)(?: still)?(?: left| remaining)?(?: (?:in|of) (?:the|our|my) budget)?\W*$|^\W*what(?:['’]s| is) left(?: of (?:the|our|my) budget)?\W*$")
_USED = lazy(r"^\W*(?:지금까지\s*|총\s*|모두\s*)?얼마(?:나)?\s*(?:썼|사용했)[가-힣 ]*\W*$|^\W*how much (?:have|did) (?:we|i) spen[dt](?: so far)?\W*$")
_EACH = lazy(r"(?:1\s?|한\s?|일\s?)?(?:인당|사람당|명당)\s*(?P<name>[가-힣][가-힣 ]{0,14}?)(?:은|는|이|가)?\s*(?:얼마[가-힣 ]*|몇[가-힣 ]*|[?？])\W*$|(?P<name2>[가-힣][가-힣 ]{0,14}?)(?:은|는|이|가|을|를)?\s*(?:1\s?|한\s?)?(?:인당|사람당|명당)\s*(?:얼마|몇)[가-힣 ]*\W*$"
             r"|^\W*(?:what(?:['’]s| is| are)|how much(?: is| are)?) (?:the |our )?(?P<en>[a-z][a-z ]{1,20}?) (?:per|for each|a) (?:person|employee|head|member)\W*$")
_ENDS = lazy(r"^\W*(?:(?P<name>.{1,30}?)(?:은|는|이|가)?\s*)?(?:언제|며칠에?)\s*(?:쯤\s*)?(?:끝|종료|완료|마무리|마감)[가-힣 ]*\W*$|^\W*when (?:does|will|do) (?P<en>.{1,30}?) (?:end|finish|be (?:done|over|finished))\W*$")
_START = lazy(r"착수|시작|개시|\b(?:start|kick-?off|begin)", re.IGNORECASE)
_LONG = lazy(r"기간|소요|걸리|\b(?:duration|length|lasts?|takes?)\b", re.IGNORECASE)
_SPAN = lazy(r"(?P<n>\d{1,4})\s?(?P<u>일|주|개월|달|년|days?|weeks?|months?|years?)", re.IGNORECASE)
_ALL = lazy(r"(?:내가|제가|지금까지|여태)?\s*(?:알려 ?준|말한|말해 ?준|기억하(?:는|고 있는)|적어 ?둔|얘기한)\s?(?:거|것|내용|사실)?(?:들)?(?:을|를)?\s*(?:전부|모두|다|싹|뭐)[가-힣 ]*\W*$|(?:뭐|뭘|무엇을)\s*(?:기억하|알고 ?있)[가-힣 ]*\W*$"
            r"|\b(?:show|list|tell)(?: me)? (?:everything|all(?: the)?(?: facts| things)?|what)(?: that)? (?:i|we)(?:['’]ve| have)? (?:told|said|gave|mentioned)\b|\bwhat do you (?:know|remember)\b")


def _number(c: Claim) -> Any:
    m = re.search(arith.AMOUNT, numerals.plain(str(c.value)), re.IGNORECASE)
    if not m:
        return None
    try:
        x = arith.amount(m.group())
    except arith.ParseError:
        return None
    return int(x) if float(x).is_integer() else x


def _one(held: List[Claim], like: Any) -> Optional[Claim]:
    """The one fact whose name is `like` and that holds a number; two of them decide nothing."""
    hits = [c for c in held if like.search(c.label) and _number(c) is not None and c.label not in _SPENT_LABEL]
    return hits[0] if len(hits) == 1 else None


def _won(x: Any, c: Claim) -> str:
    """An amount written with the unit of the fact it comes from."""
    v = str(c.value)
    return i18n.number(x) + ("원" if re.search(r"원|[만억]\s*$", v) else " won" if re.search(r"won|krw", v, re.IGNORECASE) else "")


def _spent(held: List[Claim]) -> List[Tuple[Claim, Any]]:
    return [(c, _number(c)) for c in held if c.label in _SPENT_LABEL and _number(c) is not None]


def answer(a: "Agent", text: str, n: int, state: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    held = notes.kept(state, PREFIX)
    if not held or len(text) > 120:
        return None
    t = numerals.plain(text).lower().strip()
    if _ALL.search(t):
        rows = "\n".join(f"- {c.label}: {c.value} ({say.nth(c.from_)})" for c in held)
        return notes.tell(a, text, n, "facts", say(f"알려 주신 내용입니다.\n{rows}", f"What you told me:\n{rows}"))
    got = _ending(a, t, text, n, held, say)
    if got is not None or a.open_tasks() or any(isinstance(j.skill, ListSkill) for j in a._jobs()):
        return got   # a list of expenses has its own budget (goa.listfollow)
    budget = _one(held, _BUDGET)
    m = _SPENT.match(t)
    if m and budget is not None:
        x = arith.amount(m.group("n") or m.group("en"))
        x = int(x) if float(x).is_integer() else x
        before = sum(v for _, v in _spent(held))
        shown, left = _won(x, budget), _number(budget) - before - x
        over = say(f"예산을 {_won(-left, budget)} 넘었습니다.", f"That is {_won(-left, budget)} over the budget.") if left < 0 else say(f"예산에서 {_won(left, budget)} 남았습니다.", f"{_won(left, budget)} of the budget is left.")
        return notes.keep(a, text, n, "facts", say(f"쓴 돈 {i18n.josa(shown, '을/를')} 적어 두었습니다. {over}", f"Noted {shown} spent. {over}"),
                          [Claim(f"{PREFIX}{n}", ASSUMPTION, shown, label=say(*_SPENT_LABEL))], snap=True)
    used = _spent(held)
    if (_LEFT.match(t) and budget is not None or _USED.match(t)) and used:
        total, parts = sum(v for _, v in used), " + ".join(i18n.number(v) for _, v in used)
        why = f" = {parts}" if len(used) > 1 else ""
        if _USED.match(t) or budget is None:
            return notes.tell(a, text, n, "fact", say(f"지금까지 {_won(total, used[0][0])} 썼습니다{f'({parts})' if why else ''}.", f"{_won(total, used[0][0])} spent so far{f' ({parts})' if why else ''}."))
        left = _number(budget) - total
        basis = say(f"{budget.label} {budget.value} − 쓴 돈 {i18n.number(total)}{why}", f"{budget.label} {budget.value} − {i18n.number(total)} spent{why}")
        return notes.tell(a, text, n, "fact", say(f"{_won(abs(left), budget)} {'남았습니다' if left >= 0 else '넘게 썼습니다'}({basis}).", f"{_won(abs(left), budget)} {'is left' if left >= 0 else 'over the budget'} ({basis})."))
    m = _EACH.search(t)
    heads = _one(held, _HEADS) if m else None
    if m and heads is not None and _number(heads):
        name = (m.group("name") or m.group("name2") or m.group("en")).strip()
        what = _one([c for c in held if c is not heads], re.compile(re.escape(name), re.IGNORECASE))
        if what is not None:
            x = round(_number(what) / _number(heads), 2)
            x = int(x) if float(x).is_integer() else x
            return notes.tell(a, text, n, "fact", say(f"1인당 {i18n.josa(what.label, '은/는')} {_won(x, what)}입니다({what.label} {what.value} ÷ {heads.label} {heads.value}).",
                                                      f"{_won(x, what)} of {what.label} per person ({what.label} {what.value} ÷ {heads.label} {heads.value})."))
    return None


def _ending(a: "Agent", t: str, text: str, n: int, held: List[Claim], say: "inquiry._Words") -> Optional[List["Answer"]]:
    """The last day of what begins on one fact and lasts another. The first day counts."""
    if not _ENDS.match(t):
        return None
    start = [c for c in held if _START.search(c.label) and changed.day_in(str(c.value)) is not None]
    span = [c for c in held if _LONG.search(c.label) and _SPAN.search(str(c.value))]
    if len(start) != 1 or len(span) != 1:
        return None
    first, m = changed.day_in(str(start[0].value)), _SPAN.search(str(span[0].value))
    if first is None or m is None:
        return None
    k, unit = int(m.group("n")), m.group("u").lower()
    try:
        after = days.add_months(first, k * (12 if unit.startswith(("년", "year")) else 1)) if unit.startswith(("개월", "달", "month", "년", "year")) else first + datetime.timedelta(k * (7 if unit.startswith(("주", "week")) else 1))
        last = after - datetime.timedelta(1)
    except (OverflowError, ValueError):
        return None
    return notes.tell(a, text, n, "fact", say(f"{last.year}년 {last.month}월 {last.day}일에 끝납니다({start[0].label} {start[0].value}부터 {span[0].value}, 시작일 포함).",
                                              f"It ends on {last.isoformat()} ({start[0].label} {start[0].value}, {span[0].value}, counting the first day)."))


__all__ = ["answer"]
