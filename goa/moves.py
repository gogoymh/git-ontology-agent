"""Amounts that went up or down: "사과 3개 팔고 배 2개 들어왔어", "의자 2개 더하고 책상 1개 빼줘", "used 4 apples and threw away 1 pear".

What is said is how much the amount there is moved by, never the new amount. Every clause has one item, one number and a
word for the direction; a clause without one goes the way of the clause it is joined to. "3개로 바꿔줘" names the new value.
A message this cannot read in full is left to the readers after it, and nothing is taken below zero."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, listask, listkinds, lists, log, notes, numerals
from .ontology import ASSUMPTION, Claim
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("moves")

MAX_CHARS = 300
UP, DOWN, SET = 1, -1, 0
ALL, HALF = "all", "half"

_WORDS = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_COUNTS = (r"(?:개|표|병|봉지|통|팩|박스|상자|장|권|마리|명|잔|대|자루|세트|벌|켤레|그루|캔|포기|송이|단|판|점|건|회|kg|g|킬로|그램|리터)")
_WORD_KO = lazy(rf"(?<![가-힣\d])({'|'.join(sorted(_WORDS, key=len, reverse=True))})(?=\s?{_COUNTS})|(?<![가-힣\d])(하나|둘|셋|넷)(?=\s|만|를|을|씩|$)")
_EN_WORDS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_WORD_EN = lazy(rf"\b(?:({'|'.join(_EN_WORDS)})|(another|an?(?=\s\x02)))\b")
_NUMBER = lazy(rf"[₩$]?(?P<n>{arith.AMOUNT})\s?(?P<unit>원|won\b|krw\b|%|퍼센트|프로|percent|배|{_COUNTS}|points?\b|votes?\b|units?\b|pcs\b|pieces?\b|boxes\b|bottles?\b)?", re.IGNORECASE)
# The way an amount went. "팔고", "썼고" and "들여오고" go the way of "팔았어", "썼어" and "들어왔어".
_KO_DOWN = lazy(r"팔|판매|나가|나갔|나감|출고|출하|쓰(?=고|며|면서|는|기)|썼|써(?=\s|버|서)|사용|소진|소모|소비|버리|버렸|버려|폐기|빠지|빠졌|없어졌|없앴|줄|깎|내리|내렸|내려|낮추|낮췄|낮춰|인하|빼|뺐|뺀|차감|감소|감점|먹|마셨|마시|잃|분실|파손|깨졌|깨뜨|상했|상해서|썩|기부|선물|취소|철회|덜")
# What a what-if says is lost or not there ("불량이 3개면", "10명이 안 오면"); of these the user may decide only on the last kind.
LOST = lazy(r"불량|환불|하자|파손|반품|깨지|부서지|망가지|상하|썩|분실|잃|도난|(?<![가-힣])(?:안|못)\s?(?:오|와|나오|팔리|쓰|하|사)[가-힣]{0,2}$|(?:휴가|결근)[가-힣]{0,2}(?:\s?(?:가|내|쓰))?$|빠지|나가|덜(?=\s)|\b(?:defective|defects?|broken|damaged|faulty|missing|lose|lost|break|breaks|returned|spoil(?:ed)?|absent|(?:do|does|did)(?: not|n['’]?t) (?:show up|come|turn up|sell|arrive))\b")
CHOICE = lazy(r"빠지|나가|덜")
BORROWS = lazy(r"빌리|빌려|대출|\bborrow\b")
_GAVE = lazy(r"(?<!올려)(?<!내려)(?<!깎아)(?<!빼)(?<!해)(?<!해 )(?<!려 )(?<!빼 )(?:줬|주었|나눠 ?(?:줬|주))")
_KO_UP = lazy(r"들어오|들어왔|들어옴|들여오|들여왔|들여놨|들여놓|들였|입고|(?<![가-힣])사(?=고|서|며|왔|오|옴)|샀|매입|구매|구입|채우|채웠|채워|받|추가|더하|더했|더해|보태|늘|올리|올렸|올려|인상|높이|높였|높여|생기|생겼|도착|보충|증가|가산|가점|넣|얻|주웠|만들")
_KO_MORE = lazy(r"(?<![가-힣])더(?![가-힣])")
_EN_DOWN = lazy(r"\b(?:sold|sell|used(?: up)?|use|threw|throw|thrown|lost|lose|shipped|ship|gave away|give away|gone|broke|broken|ate|drank|spoiled|discard(?:ed)?|remove[d]?|take|took|taken|cut|lower(?:ed)?|reduce[d]?|decrease[d]?|minus|drop(?:ped)?|off|less|fewer|down|subtract(?:ed)?|deduct(?:ed)?|went out|out)\b")
_EN_UP = lazy(r"\b(?:add(?:ed)?|received|receive|got|get|bought|buy|restock(?:ed)?|arrived?|came(?: in)?|more|extra|another|raise[d]?|increase[d]?|up|plus|gained?|returned|put|give|gave|bump(?:ed)?|in)\b")
_TO_KO = lazy(r"^\s?(?:으로|로)(?![가-힣])|^\s?까지")
_TO_EN = lazy(r"\b(?:to|at|is|are|=)\s*(?:be\s+)?$")
_PRICE = lazy(r"단가|가격|개당|\bprices?\b|\bunit cost\b")   # what moves is the price, whether 원 is said or not
_LEFT = lazy(r"남|있(?:어|다|음|습)|\b(?:left|remain\w*|in stock)\b")
_NOT = lazy(r"지 ?(?:않|안|말|마|못)|(?<![가-힣])(?:안|못) |\bnot\b|n['’]t\b|\bnever\b")
_JOSA = r"(?:은|는|이|가|을|를|도|만|의|에만|에는|에|에서|에게|한테|이랑|랑|하고|과|와|꺼|쪽(?:은|에)?)?"
_CUT_KO = lazy(r",(?!\d)|[;\n]|\.(?=\s|$)|(?<=고)\s|(?<=고요)\s|(?<=며)\s|(?<=는데)\s|(?<=면서)\s|(?<=해서)\s|\s그리고\s")
_CUT_EN = lazy(r",(?!\d)|[;\n]|\.(?=\s|$)|\s(?:and then|and|then|but|plus)\s")
_JOINED = lazy(rf"(?<=\d)(\s?{_COUNTS}?)(?:이랑|랑|하고|과|와)?\s(?=[^\d\x02,]{{0,3}}\x02|[^\s\d]{{1,12}}\s?\d)")
# "배는 전부 팔았어", "sold half of the pears": \x03 stands for all there is, \x04 for half of it.
_GONE = r"(?=[가-힣 ]{0,6}(?:팔|썼|쓰고|나갔|나가|먹|마셨|마시|버렸|버리|소진|상했|잃))"
_ALL_KO, _HALF_KO = lazy(rf"(?<=\x02 ) ?(?:전부 ?다|전부|모두|몽땅|싹 ?다|다){_GONE}"), lazy(rf"(?<=\x02 ) ?(?:절반|반)(?:을|은)?(?![가-힣]){_GONE}")
_ALL_EN, _HALF_EN = (lazy(rf"(?<=\b)(?:{w})(?: of)?(?: the| our| my)? (?=\x02)") for w in ("all", "half"))
_AMOUNTS = r"[\d\x03\x04]"
_LEADS = lazy(r"^\W*(?:(?:그리고|아|음|참|오늘|어제|방금|아까|지금|또|근데|그런데|그럼|이제|일단|추가로|today|yesterday|just|also|we|i|and|so|then|please|now)[\s,]+)+", re.IGNORECASE)
_ASKED_LEFT = lazy(r"(?:얼마|몇|뭐)[가-힣 ]{0,8}(?:남|있|야|돼|되)|\b(?:how many|how much|what)\b[a-z ]*\b(?:left|now|remain\w*)\b")


_HAPPENED = lazy(rf"^\W*\d[\d,]*\s?{_COUNTS}?\s*(?:이|가|은|는|을|를|정도)?\s*(?:더\s*|또\s*)?(?:불량|하자|파손|반품|분실|팔았|팔렸|판매했|나갔|출고했|깨졌|망가졌|잃어버렸|상했)[가-힣 ]{{0,8}}\W*$"
                  r"|^\W*(?:we |i )?(?:sold|lost|broke|shipped) \d[\d,]*(?: more)?(?: units?| pieces?| of them)?\W*$|^\W*\d[\d,]*(?: units?| pieces?| of them)? (?:were|was|are|is|came back|got) (?:defective|broken|damaged|sold|lost|returned|missing|faulty)\W*$")


def happened(text: str) -> bool:
    """Whether `text` ("3개 불량 났어") tells how many went, which is no new value of work that counts nothing in stock."""
    return len(text) <= 80 and bool(_HAPPENED.search(text.lower()))


def untold(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """The answer to that beside work that counts nothing in stock: a quantity of the quote is not how many were sold."""
    jobs = [j for j in a._jobs() if j.skill.settled]
    if not happened(text) or not jobs or any(j.skill.owns(text) for j in jobs):
        return None
    say = inquiry._Words(a.lang)
    return notes.tell(a, text, n, "talk", say(f"‘{text.strip()}’라고 하신 것은 지금 업무의 값이 아니라서 반영하지 않았습니다. 수량을 고치려면 바꿀 값을 ‘수량 …개로 바꿔줘’처럼 말씀해 주세요.",
                                              f"“{text.strip()}” is no value of the work there is, so I changed nothing. To change a quantity, say the new one: “change the quantity to …”."))


class Move(NamedTuple):
    item: int          # the place of the item in the names asked about; -1 for one that is not there
    by: Any            # a number, or ALL or HALF of what there is
    way: int           # UP, DOWN, or SET for a new value said beside a move
    money: bool
    said: str          # the clause it was read in


def _way(clause: str, money_list: bool) -> Optional[int]:
    """The direction the words of a clause say, or None when it says none."""
    if clause.isascii():
        down, up = _EN_DOWN.search(clause), _EN_UP.search(clause)
        return DOWN if down else UP if up else None
    if money_list and re.search(r"썼|쓰|샀|사(?=고)|냈|결제|지출", clause) and not re.search(r"깎|빼|뺐|줄|내리|내려", clause):
        return UP if _KO_MORE.search(clause) else None   # money spent on it adds to what was spent, and may be another purchase
    if _KO_DOWN.search(clause) or _GAVE.search(clause):
        return DOWN
    return UP if _KO_UP.search(clause) or _KO_MORE.search(clause) else None


def _marked(t: str, names: Sequence[str]) -> Tuple[str, List[int]]:
    """`t` with each name replaced by one mark, and which name each mark stands for."""
    spots: List[Tuple[int, int, int]] = []
    for k, name in sorted(enumerate(names), key=lambda x: -len(x[1])):
        for word in dict.fromkeys((name.lower(), re.sub(r"(?<=[a-z]{2}[^s])s$", "", name.lower()))):
            if not word:
                continue
            pat = rf"(?<![a-z0-9]){re.escape(word)}(?:e?s)?(?![a-z0-9])" if word.isascii() else rf"(?<![가-힣]){re.escape(word)}{_JOSA}(?![가-힣])"
            for m in re.finditer(pat, t):
                if not any(a < m.end() and m.start() < b for a, b, _ in spots):
                    spots.append((m.start(), m.end(), k))
    spots.sort()
    out, last = [], 0
    for a, b, _ in spots:
        out += [t[last:a], "\x02 "]
        last = b
    return "".join(out) + t[last:], [k for _, _, k in spots]


def _digits(t: str) -> str:
    t = numerals.digits(t)
    if t.isascii():
        return _WORD_EN.sub(lambda m: str(_EN_WORDS.get(m.group(1), 1)) + (" more" if m.group(2) == "another" else ""), t)
    return numerals.plain(_WORD_KO.sub(lambda m: str(_WORDS[m.group(1) or m.group(2)]), t))   # "만원 내리고"


def read(text: str, names: Sequence[str], money_list: bool = False) -> List[Move]:
    """The moves `text` says of the items called `names`; [] unless every clause of it is one."""
    t = " ".join(text.lower().split())
    if not names or len(t) > MAX_CHARS or not re.search(rf"\d|[십백천만]\s?원|전부|모두|몽땅|다 |반|{'|'.join(_WORDS)}|\b(?:an?|another|all|half|{'|'.join(_EN_WORDS)})\b", t) or _NOT.search(t):
        return []
    # "사과 3개 팔았어. 몇 개 남았어?": the answer to the change says it
    said = [s for s in re.split(r"(?<=[.!?？])\s+", t) if s.strip()]
    while len(said) > 1 and _ASKED_LEFT.search(said[-1]):
        said.pop()
    t = " ".join(said)
    if re.search(r"[?？]|얼마|몇 ", t) or inquiry.supposes(t) or re.search(r"(?:팔|쓰|빼|사|넣|더하|버리)(?:으)?(?:면|려면|ㄹ까)(?=[\s,]|$)", t):
        return []
    english = t.isascii()
    t, marks = _marked(t, names)
    t = _digits(t)
    t = _HALF_KO.sub("\x04 ", _ALL_KO.sub("\x03 ", t))
    if re.search(r"\b(?:sold|used|ate|drank|lost|threw|shipped)\b", t):
        t = _HALF_EN.sub("\x04 ", _ALL_EN.sub("\x03 ", t))
    if not marks or re.search(r"\d\s?(?:%|퍼센트|프로|percent|배)", t):
        return []
    t = re.sub(r"\d[\d,]*\s?(?:개|표|점|병|장|권|명|대)?\s?(?:중에서|중에|중|가운데)\s(?=[^,]*\d)", " ", t)   # "10개 중 3개"
    t = t if english else _JOINED.sub(r"\1, ", t)
    parts: List[str] = []
    for part in (_CUT_EN if english else _CUT_KO).split(t):
        if parts and not re.search(_AMOUNTS, parts[-1]):   # "냉장고 3개", "we got apples and 3 ..."
            parts[-1] += " " + part
        elif part.strip():
            if re.search(_AMOUNTS, part) or not parts:
                parts.append(part)
            elif "\x02" in part or not (_way(part, money_list) or _LEADS.fullmatch(part.strip() + " ")):
                return []   # an item with no number, or words about something else: not this alone
            else:
                parts[-1] += " " + part
    out: List[Tuple[int, Any, Optional[int], bool, str]] = []
    k = 0
    for part in parts:
        found, numbers = part.count("\x02"), list(_NUMBER.finditer(part))
        whole = re.search(r"[\x03\x04]", part)
        if found > 1 or len(numbers) + bool(whole) != 1 or whole and not found:
            return []
        if whole:
            out.append((marks[k], ALL if whole.group() == "\x03" else HALF, DOWN, False, part.strip()))
            k += found
            continue
        m = numbers[0]
        before, after = part[:m.start()], part[m.end():]
        if _LEFT.search(after):
            return []
        way = SET if _TO_KO.search(after) or english and _TO_EN.search(before) else _way(part.replace("\x02", " "), money_list)
        name = marks[k] if found else -1
        k += found
        called = _LEADS.sub("", " " + before).strip() if name < 0 else ""
        out.append((name, arith.amount(m.group("n")), way, bool(_PRICE.search(part) or re.match(r"원|won|krw", m.group("unit") or "") or re.search(r"[₩$]|[천만억]$", part[m.start():m.end("n")])), called or part.strip()))
    ways = [w for _, _, w, _, _ in out]
    for i, w in enumerate(ways):   # "짜장 한 표, 짬뽕 두 표 더": the word at the end is said of both, "sold 3 apples, 2 pears" the one before
        if w is None:
            near = ways[i + 1:] if not english else ways[:i][::-1]
            ways[i] = next((x for x in near if x is not None), None)
            if ways[i] is None:
                ways[i] = next((x for x in (ways[:i][::-1] if not english else ways[i + 1:]) if x is not None), None)
    if None in ways or not any(ways) or not any(n >= 0 and w for (n, *_), w in zip(out, ways)):
        return []
    if len({n for n, *_ in out if n >= 0}) != sum(n >= 0 for n, *_ in out):
        return []
    return [Move(n, by, w, money, clause) for (n, by, _, money, clause), w in zip(out, ways)]  # type: ignore[arg-type]


_FIELDS = {lists.QUOTE: "qu", lists.PLAN: "", lists.SPLIT: "a"}
_NO_MOVES = (lists.PLAN, listkinds.GPA, listkinds.CARD, listkinds.COMPARE, listkinds.RISK, listkinds.AGENDA, listkinds.ROSTER, listkinds.SIZES, listkinds.RECIPE)


def _value(job: "inquiry.Job", i: int, money: bool) -> Optional[Claim]:
    """The claim that holds the amount a move of item `i` is about: the price of a quoted item when money is said."""
    p = job.skill.name + "."
    q, u = job.state.get(f"{p}q{i}"), job.state.get(f"{p}u{i}")
    if q is not None:
        return u if money else q
    return next((c for f in "aqg" for c in [job.state.get(f"{p}{f}{i}")] if c is not None and type(c.value) in (int, float)), None)


def answer(a: "Agent", text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """One correction with every move `text` says of the items of a list; None when it says none."""
    from . import listing
    if len(text) > MAX_CHARS:
        return None
    for job in jobs:
        skill = job.skill
        if skill.kind in _NO_MOVES:
            continue
        got = read(text, [x for _, x in skill.items], skill.kind in (lists.SPENT, lists.SPLIT, lists.TABLE, listkinds.LEDGER, listkinds.SUBS))
        if not got or len(got) == 1 and got[0].item < 0:
            continue
        say, claims, short, items = inquiry._Words(a.lang), [], [], list(skill.items)
        i = listing.next_item(job)
        for m in got:
            if m.item < 0:
                x = listing.item_in(re.sub(r"\s+", " ", f"{m.said} {i18n.number(m.by)}{'원' if m.money else '개' if say.ko else ''}"), skill) if m.way == UP and re.search(r"[^\W\d_]", m.said) else None
                if x is None or x.unclear or len(items) >= lists.MAX_ITEMS:
                    short.append(say(f"목록에 ‘{m.said}’ 항목이 없습니다. 지금 있는 항목은 {', '.join(x for _, x in skill.items)}입니다.", f"There is no “{m.said}” on the list. It has {', '.join(x for _, x in skill.items)}."))
                    continue
                items.append((i, x.name))
                claims += lists.item_claims(x, skill.name, i, f"req.{n}", a.lang, skill.kind)
                i += 1
                continue
            num, name = skill.items[m.item]
            c = _value(job, num, m.money)
            if c is None or type(c.value) not in (int, float):
                claims = []
                break
            by = c.value if m.by == ALL else c.value / 2 if m.by == HALF else m.by
            value = by if m.way == SET else c.value + m.way * by
            value = round(value, 6)
            if value < 0 and skill.kind != listkinds.FLOW:
                what = "" if m.money or skill.kind in (lists.SPENT, listkinds.LEDGER) else {"score": "점", "vote": "표"}.get(skill.kind, "개")
                short.append(say(f"{i18n.josa(name, '은/는')} {i18n.number(c.value)}{what} 남아 있어 {i18n.number(m.by)}{what}{'을' if what in ('점',) else '를'} 뺄 수 없습니다.", f"There are only {i18n.number(c.value)} of {name}, so {i18n.number(m.by)} can't come off."))
                continue
            claims.append(Claim(c.id, ASSUMPTION, int(value) if float(value).is_integer() else value, label=c.label))
        if short:
            _log.info("req.%d takes more than there is, or names no item of %s: nothing changed", n, skill.name)
            return notes.tell(a, text, n, "list", " ".join([*short, say("바꾼 것은 없습니다.", "I changed nothing.")]), job.ref)
        if not claims:
            continue
        _log.info("req.%d moves %d amounts of %s", n, len(claims), skill.name)
        return listing._commit(a, text, n, job, items, claims) if items != list(skill.items) else listask._correct(a, text, n, job, claims)
    return None


__all__ = ["ALL", "DOWN", "HALF", "Move", "SET", "UP", "answer", "read"]
