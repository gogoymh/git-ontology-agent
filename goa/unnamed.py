"""A list nobody gave a name: "점심 12000원, 택시 8500원", "민수 80점, 영희 90점", "이번 달 카드값: 식비 45만, 교통 12만".

What kind it is, its units and words say: points are scores, a target with where it stands is a goal, an amount of money is
what was spent, and amounts that share a word ("A팀 매출, B팀 매출") a plain table.
A message is a list only when all of it is two items or more; anything else is left alone."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from . import arith, listkinds, lists, numerals
from .lists import Item, Read
from .patterns import lazy

MAX_CHARS = 1000
_HEAD = lazy(r"^(?P<head>[^:：\d\n]{1,30})[:：]\s*(?P<body>\S.*)$", re.DOTALL)
_SPENT_HEAD = lazy(r"카드|생활비|용돈|쓴|지출|결제|구매|산 ?(?:거|것)|교통비|식비|영수증|\b(?:card|bill|spent|spending|bought|purchases?|receipt)\b", re.IGNORECASE)
_GOAL = lazy(rf"^(?P<name>[^\d,:：]{{1,30}}?)\s*목표(?:는|가|치)?\s*(?P<g>{arith.AMOUNT})\s?(?P<u>[가-힣]{{1,3}}?|%)?\s*(?:이고|인데|,)\s*(?:현재|지금|실적)(?:은|는)?\s*(?P<a>{arith.AMOUNT})\s?(?P<v>[가-힣]{{1,3}}?|%)?(?:이야|야|입니다)?\s*[.!]*$"
             rf"|^(?P<name_en>[a-z][a-z -]{{1,30}}?) (?:target|goal)(?: is| of)? (?P<g_en>{arith.AMOUNT})[a-z ]{{0,12}}, (?:now|currently|so far)(?: at)? (?P<a_en>{arith.AMOUNT})[a-z ]{{0,12}}[.!]*$", re.IGNORECASE)
_EITHER = lazy(r"^(?:월세|보험료|rent)$", re.IGNORECASE)   # an input of some work, and what people spend on
_NO_WORD = lazy(r"(?:^|\s)(?:말고|아니|아니고|대신|이상|이하|최대|최소|약|대략|그냥|make|not|instead|use|set|keep|it|than|under|over|within|at|is|are|was|we|i|you|to|from)(?:\s|$)")
_TAIL = lazy(r"\s*(?:(?:을|를)?\s?(?:맞았|받았|나왔|썼|냈|샀|결제했)(?:어|다|음|어요|습니다)|이야|입니다|이에요|예요)$")
_POINTS = lazy(r"^(?P<name>(?:\d{1,3}\s?(?=[가-힣]))?[^\d,:：]{1,30}?)(?:이|가|은|는)?\s*(?P<n>\d{1,4}(?:\.\d+)?)\s?(?:점|points?|pts?)$", re.IGNORECASE)
_PRICED = lazy(rf"^(?P<name>(?:\d{{1,3}}\s?(?=[가-힣]))?[^\d,:：₩$]{{1,30}}?)(?:에|은|는|이|가)?\s*(?P<money>[₩$]?(?:{arith.AMOUNT})\s?(?:원|won\b|krw\b)?)$", re.IGNORECASE)
_MONEY = lazy(r"[₩$]|원|\d\s?[천만억]|\b(?:won|krw)\b", re.IGNORECASE)
_NO_NAME = lazy(r"^(?:총액?|합계|수량|단가|가격|할인율?|부가세율?|기본급|월급|시급|연봉|근속|예산|금리|이자|원금|대출금|기간|보증금|배송비|정가|원가|판매가|매출|비용|고정비|변동비|매출액|수입|지출|키|몸무게|나이"
                r"|total|quantity|price|unit price|discount|vat|tax|budget|salary|rate|cost|revenue|sales|income|shipping|deposit|principal|height|weight)$", re.IGNORECASE)
_WORK = lazy(r"해 ?(?:줘|주세요)|견적|청구|계산|정산|나눠|바꿔|변경|추가|빼|얼마|[?？]|\b(?:quote|invoice|split|calculate|add|change|if|how|what)\b", re.IGNORECASE)


def _common(names: List[str]) -> List[str]:
    """Names without the last word all of them have: "A팀 매출", "B팀 매출"."""
    ends = {n.split()[-1].lower() for n in names}
    return [n.rsplit(None, 1)[0] for n in names] if len(ends) == 1 and all(len(n.split()) > 1 for n in names) else names


_PERIOD = lazy(r"^(?:\d{1,4}\s?(?:월|년|분기|주차|주|일|차)|[월화수목금토일]요일|q\d|jan\w*|feb\w*|mar\w*|apr\w*|may|june?|july?|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)$", re.IGNORECASE)


def _periods(names: List[str]) -> Tuple[List[str], str]:
    """"1월 매출, 2월, 3월" and "매출 1월, 2월, 3월": the periods alone, and what every one of them is an amount of."""
    if len(names) > 1 and all(_PERIOD.match(n) for n in names[1:]):
        for period, what in ((names[0].partition(" ")[0], names[0].partition(" ")[2]), (names[0].rpartition(" ")[2], names[0].rpartition(" ")[0])):
            if what and _PERIOD.match(period):
                return [period, *names[1:]], what
    return names, ""


def read(text: str) -> Optional[Read]:
    """The list `text` is, or None."""
    t = " ".join(numerals.plain(text).split()).strip(" .!~")
    if len(t) > MAX_CHARS or not re.search(r"\d", t) or _WORK.search(t):
        return None
    try:
        return _goal(t) or _items(t)
    except arith.ParseError:
        return None


def _goal(t: str) -> Optional[Read]:
    m = _GOAL.match(t)
    if not m:
        return None
    g = m.groupdict()
    return Read(listkinds.GOAL, [Item((g["name"] or g["name_en"]).strip(), g=listkinds.number(g["g"] or g["g_en"]), a=listkinds.number(g["a"] or g["a_en"]))], {}, [])


def _items(t: str) -> Optional[Read]:
    m = _HEAD.match(t)
    head, body = (m.group("head").strip(), m.group("body")) if m else ("", t)
    parts = [re.sub(r"^(?:and|그리고)\s+", "", p.strip()) for p in lists._PART.split(_TAIL.sub("", body)) if p and p.strip()]
    if not 2 <= len(parts) <= lists.MAX_ITEMS or m and any(p.search(head) for _, p in lists._KINDS):
        return None
    marks = [_POINTS.match(p) for p in parts]
    if all(marks):
        return _list(listkinds.SCORE, [Item(x.group("name").strip(), a=listkinds.number(x.group("n"))) for x in marks if x])
    if not all(_MONEY.search(p) for p in parts) and not (_SPENT_HEAD.search(head) and any(_MONEY.search(p) for p in parts)):
        return None   # under "생활비:" an amount needs no 원
    rows = [_PRICED.match(p) for p in parts]
    if not all(rows):   # "사과 3개 2000원씩": what was bought, with no VAT, as nobody said a quote
        items = [lists.item(p, lists.SPENT) for p in parts]
        return _list(lists.SPENT, [x for x in items if x is not None]) if all(x is not None and not x.unclear for x in items) else None
    names = [x.group("name").strip() for x in rows if x]
    if not head:
        names, head = _periods(names)
    short = _common(names)
    spent = _SPENT_HEAD.search(head) if head else short == names
    return _list(lists.SPENT if spent else lists.TABLE, [Item(n, a=listkinds.number(re.search(arith.AMOUNT, x.group("money"), re.IGNORECASE).group())) for n, x in zip(short, rows) if x], head)  # type: ignore[union-attr]


def _list(kind: str, items: List[Item], head: str = "") -> Optional[Read]:
    names = [x.name.lower() for x in items]
    if not head and (any(_NO_NAME.match(n) for n in names) or all(_EITHER.match(n) for n in names)) or any(_NO_WORD.search(n) for n in names) or len(set(names)) < len(names):
        return None
    return Read(kind, items, {}, [])


__all__ = ["read"]
