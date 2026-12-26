"""A quote with items that have a quantity and no price: "견적서: 의자 4개, 책상 2개", "Quote: 4 chairs and 2 desks".

A price nobody said is undecided: it is asked for, and no total is made of a usual one. Each reply writes its prices into the
message it was asked about ("의자 4개" becomes "의자 4개 개당 120000원"), so what was said so far is that message alone."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, lists, numerals
from .patterns import lazy

_KO = lazy(rf"^(?P<name>[^\d:：₩$]{{1,30}}?)\s*[:：]?\s*(?P<q>\d[\d,]*(?:\.\d+)?)\s?{lists._COUNT}(?:를|을|씩)?$")
_KO_FIRST = lazy(rf"^(?P<q>\d[\d,]*)\s?{lists._COUNT}(?:의|짜리)?\s+(?P<name>[^\d:：₩$]{{1,30}})$")
_EN = lazy(r"^(?P<q>\d[\d,]*)\s+(?:x\s+)?(?P<name>[a-z][a-z -]{1,29})$", re.IGNORECASE)
_NO_NAME = lazy(rf"^(?:{lists._COUNT}|%|won|krw|people|persons?|days?|hours?|months?|years?|weeks?|percent|off|discount|quantity|qty|of|수량|개수|인원|단가|가격|기간|할인|부가세|세율|유효기간|납기)(?:은|는|이|가)?$", re.IGNORECASE)
_ENDS = lazy(r"\s*(?:견적서?|청구서)?(?:을|를)?\s*(?:내|뽑아?|작성해?|만들어|써|부탁해?|해)?\s*(?:줘요?|주세요|줄래요?|please)?\s*[.!~]*$", re.IGNORECASE)
_PRICE = lazy(rf"[₩$]?(?:{arith.AMOUNT})\s?(?:원|won\b|krw\b)?", re.IGNORECASE)
_BOTH = lazy(r"둘 ?다|모두|전부|각각|똑같이|\b(?:both|all of them|each of them|every one)\b", re.IGNORECASE)
_WHOLE = lazy(r"총|합쳐|합해|합계|모두 ?(?:해서|합)|\b(?:in total|altogether|for all)\b", re.IGNORECASE)


# "커튼 3개랑 이불 2개", "커튼 3개 이불 2개": two items with no comma between them
_JOINED = lazy(rf"(?<=\d)(\s?{lists._COUNT})(?:(?:이랑|랑|하고|과|와)\s+|\s+(?=[^\d\s,:]{{1,20}}\s?\d[\d,]*\s?{lists._COUNT}))", re.IGNORECASE)


def _plain(text: str) -> str:
    return _JOINED.sub(r"\1, ", numerals.plain(text))


class Bare(NamedTuple):
    name: str
    q: str
    part: str     # as it is written in the message


def bare(text: str, known: Sequence[str]) -> List[Bare]:
    """The items of the quote `text` begins that have a quantity and no price; [] when it begins no quote of items."""
    if len(text) > 4000 or not re.search(r"견적|청구서|인보이스|\b(?:quot|invoice|estimate)", text, re.IGNORECASE):
        return []
    head, body = lists._body(_plain(text))
    if not head or not next((p for k, p in lists._KINDS if k == lists.QUOTE)).search(head) or lists._OTHER_WORK.search(head) or re.search(r"[?？]\s*$", body):
        return []
    words, out = {w.lower() for w in known}, []
    for part in lists._PART.split(lists._PRICE_OF.sub(" ", body)):
        said = _ENDS.sub("", (part or "").strip())
        if not said or lists.item(said, lists.QUOTE) is not None:
            continue
        m = _KO.match(said) or _KO_FIRST.match(said) or _EN.match(said)
        if not m or not re.search(r"[^\W\d_]", m.group("name")) or _NO_NAME.match(m.group("name").strip()):
            if re.search(r"\d", said) and any(re.search(rf"(?<![a-z가-힣]){re.escape(w)}", said.lower()) for w in words if len(w) > 1) and not re.search(r"할인|부가세|vat|discount|tax", said, re.IGNORECASE):
                return []   # a quantity or a unit price of its own: a quote of one item, which the spec makes
            continue
        name = " ".join(lists._braced(m.group("name")).split())
        if name.lower() in words:
            return []
        out.append(Bare(name, m.group("q"), said))
    return out


def ask(missing: Sequence[Bare], ko: bool) -> str:
    names = ", ".join(b.name for b in missing)
    first = missing[0].name
    if ko:
        return (f"{names}의 단가를 아직 몰라 금액을 계산하지 않았습니다. 하나에 얼마인가요? "
                + (f"‘{i18n.josa(first, '은/는')} 12만원’처럼 답해 주세요." if len(missing) == 1 else f"‘{i18n.josa(first, '은/는')} 12만원, {i18n.josa(missing[1].name, '은/는')} 30만원’처럼 답해 주세요."))
    return (f"I don't know the unit price of {i18n.join([b.name for b in missing], 'en')} yet, so I worked out no total. How much is one? Reply like “"
            + ", ".join(f"{b.name} {p} won" for b, p in zip(missing, ("120000", "300000"))) + "”.")


def filled(source: str, reply: str, missing: Sequence[Bare]) -> Tuple[str, str]:
    """(`source` with the prices `reply` gives, what else the reply says); the source as it was when it gives none."""
    t, prices, used = numerals.plain(reply), {}, []
    spots = sorted(((m.start(), m.end(), b) for b in sorted(missing, key=lambda b: -len(b.name)) for w in dict.fromkeys((b.name, re.sub(r"(?<=[a-z]{2}[^s])s$", "", b.name)))
                    for m in [re.search(re.escape(w), t, re.IGNORECASE)] if m), key=lambda x: (x[0], -x[1]))
    spots = [x for i, x in enumerate(spots) if not any(y[0] <= x[0] and x[1] <= y[1] for y in spots[:i])]
    for i, (a, b, x) in enumerate(spots):
        stop = spots[i + 1][0] if i + 1 < len(spots) else len(t)
        found = [m for m in _PRICE.finditer(t, b, stop) if not re.match(rf"\s?(?:{lists._COUNT}|%|퍼센트|percent)", t[m.end():]) and not lists._PART.search(t[b:m.start()].rstrip())]
        if found:
            prices[x.name] = (found[0].group().strip(), bool(_WHOLE.search(t[b:min(stop, found[0].end() + 8)])))
            used.append((a, found[0].end()))
    if not spots:
        found = [m for m in _PRICE.finditer(t) if not re.match(rf"\s?(?:{lists._COUNT}|%|퍼센트|percent)", t[m.end():])]
        if len(found) == len(missing) and not re.search(r"[^\W\d_]{2,}\s*(?:은|는|이|가)\s*$", t[:found[0].start()] if len(missing) == 1 and not re.search(r"단가|개당|하나|가격|price", t[:found[0].start()]) else ""):
            prices = {b.name: (m.group().strip(), bool(_WHOLE.search(t))) for b, m in zip(missing, found)}
        elif len(found) == 1 and _BOTH.search(t):
            prices = {b.name: (found[0].group().strip(), False) for b in missing}
        used = [(found[0].start(), found[-1].end())] if prices else []
    if not prices:
        return source, reply
    ko, out = bool(re.search(r"[가-힣]", source)), _plain(source)
    for b in missing:
        if b.name in prices:
            price, whole = prices[b.name]
            price = i18n.number(arith.amount(re.sub(r"[₩$]|\s?(?:원|won|krw)$", "", price, flags=re.IGNORECASE))).replace(",", "")
            out = out.replace(b.part, f"{b.name} {b.q}개 {'모두 합쳐서' if whole else '개당'} {price}원" if ko else f"{b.q} {b.name} at {price} won {'in total' if whole else 'each'}", 1)
    rest = t
    for a, b in reversed(used):
        rest = rest[:a] + "\n" + rest[b:]
    return out, rest


def more(rest: str) -> Tuple[List[str], List[str]]:
    """(items and rates to put into the quote, parts with a number nothing reads) of what a reply says besides its answer."""
    items, unread = [], []
    for part in lists._PART.split(rest):
        said = re.sub(r"^\W*(?:그리고|또|and|also|plus)\s+|\s*(?:도\s*)?(?:추가|포함|적용|넣어|더해)(?:해|서)?\s?(?:줘|주세요|줄래)?$|^\W*add\s+", "", (part or "").strip(" .!~"), flags=re.IGNORECASE).strip()
        if not re.search(r"\d", said) and not re.search(r"부가세|\bvat\b", said, re.IGNORECASE):
            continue
        if lists.item(said, lists.QUOTE) is not None or _KO.match(said) or _EN.match(said) or re.search(r"할인|부가세|discount|\bvat\b", said, re.IGNORECASE):
            items.append(said)
        else:
            unread.append(said)
    return items, unread


__all__ = ["Bare", "ask", "bare", "filled", "more"]
