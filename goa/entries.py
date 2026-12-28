"""What is said of the items of a list, however it is worded: a new value, a value moved by some amount, an item more or less, a new name.

    점심은 12,000원이 아니라 13,000원이었어 / I got lunch wrong, it is 13,000        a value
    점심 천원 올려줘 / 점심 올려서 13,000원 / take 4 off the intro                   by how much, or to how much (goa.relative)
    점심이랑 커피를 각각 13,000원, 5,000원으로                                      two rows (goa.pairs)
    택시는 없던 걸로 해줘 / 아 맞다 간식 3,000원도 있어 / 택시 대신 버스 1,500원으로     the items
    토론 말고 질문이었어 / Rename debate to questions                               a name
    점심이 13,000원이면? / 택시 빼면 얼마야? / what if I add snacks 3,000?           the same, worked out and not stored

The items and the numbers are marked as goa.frames marks the names of a work, and the wordings of a new value are the ones of
goa.frames: a list has none of its own. A message is taken only when all of it is read, every clause a change of one and the same
list; anything else is left to the readers after this one. What a what-if says is turned into the change it supposes and read by the
same code, so its answer is what the change would come to."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import frames, i18n, inquiry, listask, listing, listkinds, lists, log, notes, offers, pairs, quantity, relative, specskill, whatif
from .frames import NAME, NUM, JOB, Number
from .ontology import ASSUMPTION, CONSTRAINT, DECISION, Claim, State, same_value
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("entries")
MAX_CHARS = 240

_MONEY = (lists.SPENT, lists.SPLIT, lists.TABLE, lists.QUOTE, listkinds.LEDGER, listkinds.FLOW, listkinds.SERIES, listkinds.PAY, listkinds.PORTFOLIO, listkinds.SUBS, listkinds.COST)
_COUNTED = (listkinds.SCORE, listkinds.STOCK, listkinds.VOTE, listkinds.SHOPPING, listkinds.RECIPE, listkinds.MEALS, listkinds.WORKOUT, listkinds.AGENDA, lists.PLAN)
KINDS = _MONEY + _COUNTED      # the kinds whose items have one value each, and a quote with its two


# --- marks --------------------------------------------------------------------------------------------------------------------------
class Entry(NamedTuple):
    i: int               # the number of the item
    field: str           # "q" or "u" when it is said, "" for the item itself
    word: str            # as it is written


class Marked(NamedTuple):
    t: str               # lowercased, and
    raw: str             # as it was written, each with the same marks at the same places
    job: Any
    items: Dict[str, Entry]
    numbers: Dict[str, Number]
    said: Dict[str, str]        # each mark as it was written

    def plain(self, s: str) -> str:
        """A part of `raw` as it was written."""
        return re.sub("[\ue000-\ue37f]", lambda m: self.said.get(m.group(), ""), s)


_J_AFTER = (r"(?:이라고|라고|이랑|랑|하고|에서|에다가?|에게서?|한테서?|이나|까지|부터|마다|보다|은|는|이|가|을|를|만|도|의|에|로|으로|와|과|고|이(?=는|가|를|도|랑|한테|네)(?:는|가|를|도|랑|한테|네))")
_FIELD_KO = {"q": "수량|개수|갯수", "u": "단가|개당 ?가격|가격"}
_FIELD_EN = {"q": "quantity|qty|count|number", "u": "unit price|price|unit cost"}
_OWN_FIELD = lazy(r"\s?(?:금액|비용|가격|점수|득표수?|표 ?수|재고|수량|개수|기간|일수|급여|월급|매출|값|칼로리|시간)(?=\s|$|은|는|이|가|을|를|도|만)|(?:['’]s)? (?:amount|cost|price|score|votes|value|figure|number|quantity|days|duration|length|pay|salary|calories|budget)\b")
_UNIT = lazy(r"\s?(%p?|퍼센트|프로|percent(?![a-z])|원|won(?![a-z])|krw(?![a-z])|개월|시간|분|minutes?(?![a-z])|mins?(?![a-z])|hours?(?![a-z])|일간|일|주일|주|days?(?![a-z])|weeks?(?![a-z])|점|points?(?![a-z])|pts?(?![a-z])|표|votes?(?![a-z])|kcal(?![a-z])|칼로리|calories(?![a-z])|kg(?![a-z])|킬로그램|킬로|그램|grams?(?![a-z])|g(?![a-z])|ml(?![a-z])|밀리리터|리터|l(?![a-z])|km(?![a-z])|큰술|작은술|스푼|컵|cups?(?![a-z])|"
              r"개|대|명|장|권|병|잔|박스|상자|세트|벌|켤레|자루|통|팩|봉지|판|단|마리|그루|건|회|번|병|units?(?![a-z])|pcs(?![a-z])|pieces?(?![a-z])|boxes(?![a-z])|packs?(?![a-z])|bottles?(?![a-z])|loaves(?![a-z])|sets?(?![a-z]))(?=$|[^0-9a-z가-힣]|(?:이|가|은|는|을|를|으|로|의|인|일|라|만|도|에|야|였|네|입|정|짜|씩|와|과|랑|하|까|면|임|지|죠|말|아|요|대|때|나|더|어|쯤|보|빼|추))")
_PERCENT = ("%", "퍼센트", "프로", "percent")
_ORDER_KO = ("첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열")
_ORDER_EN = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_NTH = lazy(rf"(?:맨 ?)?(?:(?P<ko>{'|'.join(_ORDER_KO)}|\d{{1,2}})\s?번째|(?P<kolast>마지막))\s?(?:항목|품목|거|것|줄|칸|사람|단계|안건)|(?:the )?(?:(?P<en>{'|'.join(_ORDER_EN)})|(?P<enlast>last|final)) (?:item|entry|line|row|one|stage|person)\b")


def _called(name: str) -> List[str]:
    """The ways an item is called: "figs" is a "fig" too, "밀 가루" is "밀가루"."""
    low = name.lower()
    out = [low, lists._singular(low)]
    if low.isascii() and re.search(r"[a-z]{3}$", low) and not low.endswith("s"):
        out.append(low + "s")
    if re.search("[가-힣]", low):
        out.append(low.replace(" ", ""))
    return [w for w in dict.fromkeys(out) if w]


def _pattern(w: str) -> str:
    if re.search("[가-힣]$", w):
        return rf"(?<![가-힣a-z0-9]){re.escape(w)}(?=$|[^가-힣]|{_J_AFTER}(?:$|[^가-힣])|값|금액|단가|수량|이|야|였)" if len(w) > 1 else rf"(?<![가-힣a-z0-9]){re.escape(w)}(?=$|[^가-힣]|{_J_AFTER}(?:$|[^가-힣])|값)"
    return rf"(?<![a-z0-9가-힣]){re.escape(w)}(?![a-z0-9])"


def _named(t: str, skill: Any) -> List[Tuple[int, int, int]]:
    """(start, end, number) of every item of `skill` in `t`, a longer name before a shorter one."""
    out: List[Tuple[int, int, int]] = []
    words = sorted(((w, i) for i, x in skill.items for w in _called(x)), key=lambda p: -len(p[0]))
    for w, i in words:
        if w not in t:
            continue
        for m in re.finditer(_pattern(w), t):
            if not any(a < m.end() and m.start() < b for a, b, _ in out):
                friendly = re.match(r"이(?=(?:는|가|를|도|만|한테|네|의)(?![가-힣]))", t[m.end():])     # "도윤이는"
                out.append((m.start(), m.end() + (1 if friendly else 0), i))
    for m in _NTH.finditer(t):
        g = m.groupdict()
        k = len(skill.items) if g["kolast"] or g["enlast"] else _ORDER_KO.index(g["ko"]) + 1 if g["ko"] in _ORDER_KO else int(g["ko"]) if g["ko"] else _ORDER_EN.index(g["en"]) + 1
        if 0 < k <= len(skill.items) and not any(a < m.end() and m.start() < b for a, b, _ in out):
            out.append((m.start(), m.end(), skill.items[k - 1][0]))
    return sorted(out)


def _job(t: str, jobs: Sequence[Any]) -> Tuple[Any, bool]:
    """(the one list `t` is about, whether it is named or the only one): the list it calls by its name, else the one that has an item it names."""
    listed = [j for j in jobs if isinstance(j.skill, lists.ListSkill)]
    own = [j for j in listed if _named(t, j.skill)]
    called = [j for j in listed if j.skill.owns(t)]
    both = [j for j in own if j in called]
    for some in (both, own if not called else []):
        if len(some) == 1:
            return some[0], True
        if some:
            return None, False
    among = called or listed
    return (max(among, key=lambda j: int(j.skill.name[4:])), len(among) == 1) if among else (None, False)


def mark(text: str, jobs: Sequence[Any]) -> Optional[Marked]:
    """`text` with the items of the one list it is about and its numbers replaced; None when there is no such list."""
    raw = " ".join(str(text).split())
    t = raw.lower()
    if len(t) != len(raw):
        return None
    job, _ = _job(t, jobs)
    if job is None or job.skill.kind not in KINDS:
        return None
    skill = job.skill
    if skill.kind == lists.PLAN:
        for word, as_said in (("하루", "1일"), ("이틀", "2일"), ("사흘", "3일"), ("나흘", "4일"), ("열흘", "10일"), ("보름", "15일"), ("일주일", "1주일")):
            raw = re.sub(rf"(?<![가-힣]){word}", as_said, raw)
    for k, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1):
        raw = re.sub(rf"\b{word}(?= (?:more|extra|additional|fewer|less) (?:days?|weeks?|minutes?|points?|votes?|units?|hours?)\b)", str(k), raw, flags=re.IGNORECASE)
    t = raw.lower()
    spots: List[Tuple[int, int, str, Any]] = []
    for a, b, i in _named(t, skill):
        field, word = "", t[a:b]
        if job.state.get(f"{skill.name}.q{i}") is not None:
            for f in "qu":
                m = re.compile(rf"(?:의)?\s?(?:{_FIELD_KO[f]})|(?:['’]s)? (?:{_FIELD_EN[f]})\b").match(t, b)
                before = re.search(rf"\b(?:{_FIELD_EN[f]}) (?:of|for|on) (?:the |my )?$", t[:a])
                if m or before:
                    field, a, b = f, before.start() if before else a, m.end() if m else b
                    break
        elif skill.kind != lists.QUOTE:
            m = _OWN_FIELD.match(t, b)
            m = None if m and m.group().strip() == "pay" and skill.kind != listkinds.PAY else m    # "who does Park pay?"
            b = m.end() if m else b
            before = re.search(r"\b(?:amount|cost|price|score|value|quantity|number|votes|pay|days) (?<![\d,] days )(?:of|for) (?:the |my )?$", t[:a])
            a = before.start() if before else a
        spots.append((a, b, "item", Entry(i, field, word)))
    for w in sorted({*getattr(skill, "triggers", ()), skill.kind_title.lower()}, key=len, reverse=True):
        for m in re.finditer((r"(?<![a-z])" if w.isascii() else r"(?<![가-힣])") + re.escape(w) + (r"(?![a-z])" if w.isascii() else r"(?:표|서)?(?=$|[^가-힣]|에서?|의|은|는)"), t):
            if not any(a < m.end() and m.start() < b for a, b, _, _ in spots):
                spots.append((m.start(), m.end(), "work", job))
    blank = list(t)
    for a, b, _, _ in spots:
        blank[a:b] = "·" * (b - a)
    left = "".join(blank)
    left = re.sub(r"(?<=[\da-z원개명표점분일대%])에서(?=\s?[₩$]?\d)", "→→", left)     # "8에서 12로": two numbers, and no range
    left = re.sub(r"(?<=[\da-z]) to (?=[₩$]?\d)", " \x02\x03 ", left)
    left = re.sub(r"(?<=\bby )an?(?= (?:day|week|minute|point|vote|hour|unit)\b)", lambda x: "1" + " " * (len(x.group()) - 1), left)
    raw_numbers = specskill._tokens(left)
    measured = [q for q in quantity.find(left) if ("time" in q.kinds and skill.kind in (lists.PLAN, listkinds.AGENDA, listkinds.WORKOUT)
                or skill.kind == listkinds.RECIPE and any(k in q.kinds for k in ("volume", "weight"))) and q.sizes
                and not (q.start and left[q.start - 1] in "-−")]
    measured = [q for q in measured if not (q.single and any(
        n.start == q.start and (u := _UNIT.match(left, n.end)) and u.end() == q.end for n in raw_numbers))]
    for q in measured:
        value = quantity.scalar(q.number) if q.number is not None else 0
        spots.append((q.start, q.end, "number", Number(value, t[q.start:q.end], q.unit)))
    for n in raw_numbers:
        a, b, value = n.start, n.end, n.value
        if any(q.start < b and a < q.end for q in measured):
            continue
        if re.match(r"월(?![가-힣]*\s?\d*원)", left[b:]) and re.fullmatch(r"\d{1,2}", left[a:b]):
            continue   # "4월": a name
        if re.match(r"\s?(?:등(?![가-힣]*급)|위(?!스키)|년(?=[에이간]|\s|$)|시(?=\s|에|부터))", left[b:]) and re.fullmatch(r"\d{1,2}", left[a:b]):
            continue   # "1등", "1년에", "10시에": a place and a time, and no value
        if left[a:b] == "one" and re.match(r"\s?(?:[:,.\-–?]|$|more\b|item\b|thing\b|else\b)", left[b:]):
            continue   # "I forgot one: …"
        if re.match(r"\s?(?:달(?=에|\s|$|간|이면)|사람|번(?!째))", left[b:]) and re.fullmatch(r"한|1|일", left[a:b]):
            continue   # "한 달에", "한 사람당"
        times = re.match(r"\s?배|\s?times\b|x\b", left[b:])
        if value is None and times and re.fullmatch(r"\d{1,6}(?:\.\d{1,4})?", left[a:b]):
            value = float(left[a:b]) if "." in left[a:b] else int(left[a:b])
        if value is None or value != value or value < 0 or value > lists.MAX_ITEMS * 10 ** 15 or a and left[a - 1] in "-−":
            return None
        while a and left[a - 1] in "₩":
            a -= 1
        u = _UNIT.match(left, b)
        unit = u.group(1) if u else ""
        if unit in _PERCENT:
            spots.append((a, b, "number", Number(value, t[a:b], "%")))
            spots.append((b, u.end(), "percent", None))
            continue
        more = re.match(r" (?:more|extra|additional|fewer|less)( [a-z]+)\b", left[b:]) if not unit else None    # "two more days"
        apart = _UNIT.match(left, b + more.start(1)) if more else None
        if apart and apart.end() == b + more.end(1):
            unit = apart.group(1)
            spots.append((b + more.start(1), apart.end(), "gone", None))
        b = u.end() if u else b
        spots.append((a, b, "number", Number(value, t[a:b].strip(), "원" if n.currency == "KRW" else n.currency.lower() or unit)))
    if len(spots) > 90:
        return None
    out_t, out_r, last = [], [], 0
    items: Dict[str, Entry] = {}
    numbers: Dict[str, Number] = {}
    said: Dict[str, str] = {}
    works = 0
    for a, b, kind, what in sorted(spots, key=lambda s: s[0]):
        if a < last:
            return None
        if kind in ("percent", "gone"):
            c = "%" if kind == "percent" else ""
        else:
            c = chr(0xE100 + len(items)) if kind == "item" else chr(0xE280 + len(numbers)) if kind == "number" else chr(0xE000 + works)
            said[c] = raw[a:b]
            if kind == "item":
                items[c] = what
            elif kind == "number":
                numbers[c] = what
            else:
                works += 1
        out_t += [left[last:a].replace("\x02\x03", "to").replace("→→", "→ "), c]
        out_r += [raw[last:a], c]
        last = b
    out_t.append(left[last:].replace("\x02\x03", "to").replace("→→", "→ "))
    out_r.append(raw[last:])
    return Marked("".join(out_t), "".join(out_r), job, items, numbers, said)


# --- what one clause does -----------------------------------------------------------------------------------------------------------------
class Set(NamedTuple):
    item: str                    # its mark
    how: relative.Said
    number: Optional[Number]
    was: Optional[Number] = None


class Drop(NamedTuple):
    items: List[str]


class Add(NamedTuple):
    said: str                    # "간식 3,000원"
    beside: str = ""             # the item it goes next to
    after: bool = True


class Swap(NamedTuple):
    item: str
    said: str


class Rename(NamedTuple):
    item: str
    name: str


class Bought(NamedTuple):
    items: List[str]             # of a shopping list; all of it when empty


class Unclear(NamedTuple):
    """A clause that is about the list, and cannot be done as it is said."""
    ko: str
    en: str


_NEW = relative.Said(relative.TO, "", None)
_E = r"(?:[가-힣]{0,6}(?:\s?(?:줘요?|주세요|주라|주시고|줄래요?|주실래요?|줄 ?수 ?있[가-힣]{1,3}|주시겠[가-힣]{1,3}|봐요?|부탁[가-힣]{0,5}|할게요?|할래요?|하자|합시다|돼요?|됩니다|드려요?|버려요?|바랍니다|바람))?)"
_END = r"[\s.!~]*$"
_THEN = rf"(?:\s?(?:하고|고|서|다음에?|뒤에?)?[\s,]*(?:다시\s?)?(?:계산|정리|합계|합산|보여|알려|결과|정산){_E})?"
_SEP = r"(?:\s?(?:이랑|랑|와|과|하고|은|는|을|를|도)?\s?[,/]?\s?(?:그리고 )?|,? and (?:the )?|, (?:the )?| & )"
_SOME = rf"(?P<items>{NAME}(?:{_SEP}{NAME})*)"
_LEAD_KO = rf"^[\s\-•*·]*(?:(?:{frames._SORRY}|{frames._SEEN}|아 ?맞다|참고로|또)[\s,.!~]+){{0,4}}(?:우리\s)?"
_WORK = rf"(?:{JOB}(?:에서|에다가?|에|의|은|는)?[\s,:]*)?"
_DROP_KO = lazy(rf"{_LEAD_KO}{_WORK}{_SOME}(?:은|는|이|가|을|를|도|만)?\s?(?:항목(?:은|을|도)?\s?)?(?:이제|그냥|전부|모두|둘 ?다|셋 ?다|다|좀|아예|일단|더는|더 이상)?\s?"
                rf"(?:(?:빼|뺄|뺐|삭제|제외|지워|지울|지우|없애|제거|취소|날려|날리|탈락|제하|들어내){_E}|(?:없던|없는|안 ?한|뺀)\s?(?:걸|거|것|일)로\s?{_E}|(?:이제 )?필요 ?(?:가 |는 )?없{_E}|안 ?(?:사기로|하기로|해도|사도|쓰기로|쓸래|할래|할게|살래|살게){_E}){_THEN}{_END}")
_OFF_EN = r"(?:remove|delete|drop|exclude|cancel|scratch|cut|skip|omit|strike|get rid of|leave out|eliminate|cross off|cross out|take out|take off|take away|lose|kill|ditch|throw out)"
_LIST_EN = rf"(?: (?:from|off|of|on|in)(?: of)? (?:the |my |our |this )?(?:{JOB}|list|total|it|there))?"
_DROP_EN = lazy(rf"{frames._OH}{frames._POL}(?:{_OFF_EN} (?:the |my |our )?{_SOME}(?: entirely| altogether| completely)?|(?:take|leave|cut|cross|throw|get|pull) (?:the |my |our )?(?P<items2>{NAME}(?:{_SEP}{NAME})*) (?:out|off|away))(?: entirely| altogether)?{_LIST_EN}{frames._POLITE}{_END}"
                rf"|{frames._OH}(?:(?:we|i) (?:no longer|do not|don['’]?t) (?:need|want|have|buy|use) (?:the |my |our )?(?P<items3>{NAME}(?:{_SEP}{NAME})*)(?: any ?more| any longer| after all)?|(?:the |my |our )?(?P<items4>{NAME}(?:{_SEP}{NAME})*) (?:(?:is|are|was|were|got) (?:no longer needed|not needed|not needed any ?more|cancel(?:l)?ed|off the list|out|gone|called off)|(?:can|should) (?:go|be removed|be dropped|come off))|(?:forget|never ?mind) (?:about )?(?:the |my )?(?P<items5>{NAME}(?:{_SEP}{NAME})*)){frames._POLITE}{_END}")
_OK_NOT = lazy(r"안 ?(?:냈|낸 ?(?:걸|거|것)|사기로|하기로|해도 ?(?:돼|됩)|사도 ?(?:돼|됩)|쓰기로|쓸래|할래|할게|살래|살게)[가-힣]*|필요 ?(?:가 |는 )?없[가-힣]*|\b(?:do not|don['’]?t) (?:need|want|have|forget)\b|깜[빡박]|못 ?(?:냈|낸|적|넣|썼|말)[가-힣]*")
# a new item: what is said is an item, and one of these says that it was missing
_P = r"(?P<p>[^\ue000-\ue1ff?？]{1,120}?)"
_ADDV = r"(?:추가|넣|더해|더하|포함|끼워|끼우|적어|써 ?(?=줘|주|넣))"
_ADD_KO = [
    lazy(rf"{_LEAD_KO}{_WORK}(?:(?:추가로|하나 ?더|한 ?개 ?더|또|항목으?로?)[\s,:]+)?(?:(?P<by>{NAME})(?:이|가|을|를|은|는)?\s?(?:끝나고\s|바로\s|한\s)?(?P<at>앞|전|이전|뒤|후|다음)(?:에|으로|에다가?)?\s)?{_P}(?:을|를|도|만|이|가|은|는)?\s?(?:또|더|같이|함께|새로|추가로|하나|좀)?\s?{_ADDV}{_E}{_THEN}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?:그리고\s|또\s)?{_P}(?:을|를|도|이|가|은|는)?\s?(?:이?\s?(?:빠졌|빠졋|빠뜨렸|빠트렸|빼먹었|빼먹음|누락|깜[빡박]|잊었|잊어|까먹|안 ?적|안 ?넣|안 ?썼|못 ?적|못 ?넣)[가-힣]{{0,6}}){_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?:그리고\s|또\s)?{_P}(?:도|더)\s?(?:더\s)?(?:있(?:어|었|네|습|다|음|는데)|생겼|들어|썼|냈|샀)[가-힣]{{0,5}}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?:하나|한 ?개|한 ?가지|항목|한 ?명|한 ?건|추가|빠진 ?(?:게|거|것|항목))(?:이|가|을)?\s?(?:더|추가)?\s?(?:있(?:어|었|네|습|다|음|는데)[가-힣]{{0,5}}|추가{_E}|야|이야)?[\s.,:!]+{_P}(?:이야|야|이에요|예요|입니다|이요|요|추가{_E})?{_END}"),
]
_ADD_APART = lazy(rf"{_LEAD_KO}{_WORK}(?P<name>[^\ue000-\ue37f.,?？]{{1,24}}?)(?:을|를|도)?\s?{_ADDV}{_E}[\s.,!:]+(?P<n>{NUM}[^\ue000-\ue37f.?？]{{0,4}}?)(?:으로|로|이야|야|이에요|예요|입니다|임|이요|요)?\s?{_E}?{_END}")
_WITH_EN = rf"(?:,? ?(?:too|as well|also|please|pls|thanks|thank you)|{_LIST_EN[3:-2]})*"
_ADD_EN = [
    lazy(rf"{frames._OH}(?:(?:i|we) (?:forgot|missed|left out|skipped|have) (?:one|something|an item|another)(?: more| else| thing| item)*)\s?[:,.\-–]\s*{_P}{_WITH_EN}{_END}"),
    lazy(rf"{frames._OH}{frames._POL}(?:also )?(?:add|include|insert|append|throw in|toss in|put in|count in|put(?= .* (?:on|in|to|after|before)\b)) (?:in )?(?:an? (?=[a-z])|the |another )?{_P}(?: (?P<at>before|after|right after|right before) (?:the )?(?P<by>{NAME}))?(?:{_LIST_EN})?{_WITH_EN}{_END}"),
    lazy(rf"^\W*(?:(?:oh|ah|and|ok|wait|sorry|so)[\s,]+){{0,3}}(?:also|and|plus|oh)[\s,:]+(?:there(?:['’]s| is| was| are) )?(?:the )?{_P}{_WITH_EN}{_END}"),
    lazy(rf"{frames._OH}(?:(?:i|we) (?:also )?(?:forgot|missed|left out|left off|skipped|overlooked)(?: to (?:add|mention|include|put(?: in)?|say|list))?|don['’]?t forget|i also have|we also have|there(?:['’]s| is| was) also|also had) (?:about )?(?:the |an? (?=[a-z]))?{_P}{_WITH_EN}{_END}"),
    lazy(rf"{frames._OH}(?:one|another|an additional|a new) (?:more|item|thing|entry)?(?: (?:item|thing|entry|one))?(?: to add)?\s?[:,\-–]\s*{_P}{_WITH_EN}{_END}"),
]
_SWAP_KO = lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:은|는|을|를)?\s?(?:빼고|빼|뺀 ?다음|지우고|삭제하고|제외하고|제거하고|없애고|대신에?|말고|취소하고|아니고|아니라)\s?,?\s?(?:그 ?자리에\s)?{_P}(?:을|를|도|으로|로|만)?(?:\s?(?:새로|좀|더))?\s?(?:(?:{_ADDV}|해|하|바꿔|바꾸|변경|교체|대체|적어){_E}|(?:이야|야|이에요|예요|이었어요?|였어요?|입니다|이었습니다))?{_THEN}{_END}")
_SWAP_EN = lazy(rf"{frames._OH}{frames._POL}(?:(?:{_OFF_EN}|take|leave) (?:the )?(?P<item>{NAME})(?: out| off)?,? (?:and|then|and then) (?:add|include|insert|put(?: in)?|use) (?:the |an? (?=[a-z]))?{_P}(?: instead| in its place)?|(?:replace|swap|substitute|switch|exchange|change)(?: out)? (?:the )?(?P<item2>{NAME}) (?:with|for|by|to|into) (?:the |an? (?=[a-z]))?(?P<p2>[^\ue000-\ue1ff?]{{1,80}}?)"
                rf"|(?:(?:add|use|put|have|make it) )?(?P<p3>[^\ue000-\ue1ff?]{{1,80}}?) (?:instead of|in place of|rather than) (?:the )?(?P<item3>{NAME}))(?:{_LIST_EN})?{frames._POLITE}{_END}")
_CALLED = r"(?P<name>[^\ue000-\ue37f.,?？!:]{1,24}?)"
_RENAME_KO = [
    lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:이|가|은|는)?\s?(?:말고|아니고|아니라|아니구)[\s,]*(?:실은 |사실 )?{_CALLED}{frames._BE}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:의|을|를|은|는)?\s?(?:항목 ?)?(?:이름|명칭)?(?:을|를|은|는)?\s?{_CALLED}(?:으로|로|이라고|라고)\s?(?:항목 ?)?(?:이름|명칭)(?:을|를|만)?\s?(?:바꿔|바꾸|변경|고쳐|수정|해|하){_E}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:의)?\s?(?:항목 ?)?(?:이름|명칭)(?:을|를|은|는|만)?\s?{_CALLED}(?:으로|로|이라고|라고)\s?(?:바꿔|바꾸|변경|고쳐|수정|해|하|불러){_E}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:을|를|은|는)?\s?{_CALLED}(?:이라고|라고)\s?(?:바꿔|바꾸|변경|고쳐|수정|해|하|불러|부르){_E}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<item>{NAME})(?:의)?\s?(?:이름|명칭)?(?:이|가|은|는)?\s?(?:잘못 ?(?:적었|썼|말했)|틀렸)[가-힣]{{0,4}}[\s.,!]+(?:맞는 이름은 )?{_CALLED}{frames._BE}{_END}"),
]
_RENAME_EN = [
    lazy(rf"{frames._OH}(?:(?:it|that)(?: was| is|['’]s| should be| should have been) )?(?:actually |really )?(?:the )?{_CALLED},? (?:and )?not (?:the )?(?P<item>{NAME}){_END}"),
    lazy(rf"{frames._OH}(?:(?:it|that)(?: was| is|['’]s) )?not (?:the )?(?P<item>{NAME})[\s,.;]+(?:but |it['’]s |it is |it was |it should be )?(?:actually |really )?{_CALLED}{_END}"),
    lazy(rf"{frames._OH}{frames._POL}(?:rename|relabel) (?:the )?(?P<item>{NAME}) (?:to|as|into|to be) {_CALLED}{frames._POLITE}{_END}"),
    lazy(rf"{frames._OH}(?:the )?(?P<item>{NAME}) (?:should be|should have been|is|was|must be) (?:actually |really )?(?:called|named|labell?ed) {_CALLED}{frames._POLITE}{_END}"),
    lazy(rf"{frames._OH}{frames._POL}call (?:the )?(?P<item>{NAME}) {_CALLED}(?: instead)?{frames._POLITE}{_END}"),
    lazy(rf"{frames._OH}{frames._POL}(?:change|fix|correct|update|set) (?:the )?(?:name of (?:the )?(?P<item>{NAME})|(?P<item2>{NAME})(?:['’]s)? name) (?:to|as) {_CALLED}{frames._POLITE}{_END}"),
]
_NO_CALLED = lazy(r"^(?:그거|이거|저거|그것|이것|거|것|이번|다음|내일|오늘|어제|나중|아까|얼마|뭐|무엇|누구|언제|어디|여기|거기|다른 ?(?:거|것|걸)|전부|모두|다|둘 ?다|나머지|안|못|맞|정말|진짜|별로|취소|삭제|제외|비밀|평일|주말|절반|반|두 ?배|필요 ?없는?|it|that|this|them|those|so|yes|no|right|wrong|ok(?:ay)?|sure|there|here|now|later|too|(?:the )?(?:other|same)(?: one)?|enough|needed|important|true|good|bad|fine|today|tomorrow|only|just|all|both|half|sure|certain|what .*|why .*|how .*|if .*)$")
_EXTRA_KO = [   # two more ways a value is told of an item, besides the ones of goa.frames
    lazy(rf"{_LEAD_KO}{_WORK}(?P<l>{NAME})(?:은|는|이|가|을|를|도|만)?\s?{frames._MID}(?P<v>{NUM})(?:으로|로)?\s?(?:다시\s|새로\s)?(?:바뀌|바꼈|바꿨|변경됐|올랐|내렸)[가-힣]{{0,5}}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<l>{NAME})(?:은|는|이|가|을|를|도|만)?\s?(?P<w>{NUM})\s?→\s*(?P<v>{NUM})(?:으로|로)?\s?(?:다시\s|새로\s)?(?:{frames._REQ}|(?:바뀌|바꼈|바꿨|변경|올랐|내렸|늘었|줄었|됐)[가-힣]{{0,5}})?{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<l>{NAME})(?:은|는|이|가|을|를|도|만)?\s?{frames._MID}(?P<v>{NUM})(?:으로|로)\s?(?:바꿔서|바꾸고|고쳐서|해서|맞춰서)\s?(?:다시\s|한 ?번 ?더\s)?(?:보여|알려|계산|정리|합산){_E}{_END}"),
    lazy(rf"{_LEAD_KO}{_WORK}(?P<l>{NAME})(?:은|는|이|가)?\s?(?P<v>{NUM})(?:이었|였|이|인|으로|로)?(?:어요?|습니다|네요?|던데|거든요?)?{_END}"),
]
_EXTRA_EN = [
    lazy(rf"{frames._OH}{frames._THE}(?P<l>{NAME}) (?:has )?(?:changed|gone|went|moved|got changed) from (?P<w>{NUM}) to (?P<v>{NUM}){frames._POLITE}{_END}"),
    lazy(rf"{frames._OH}(?:it (?:was|is|should be) |i meant (?:to say )?|make it |that['’]s )?(?P<v>{NUM}) (?:for|on) {frames._THE}(?P<l>{NAME})(?:,? not (?P<w>{NUM}))?{frames._POLITE}{_END}"),
    lazy(rf"{frames._OH}{frames._THE}(?P<l>{NAME})(?: is| was| to| at| are| were|:)? ?(?P<v>{NUM}){_END}"),
]
_UNSURE = lazy(r"말까|고민|지 ?(?:마|말|않|못)|마세요|(?<![가-힣])(?:안|못) |필요|좋겠|했으면|으면 ?해|안 ?(?:돼|되|된|됩)|이래|이라던데|래요?[\s.!]*$(?<!줄래)(?<!줄래요)(?<!할래)(?<!할래요)(?<!주실래)(?<!주실래요)|(?:^|\s)(?:친구|옆집|누가|걔|쟤|남들)(?:가|는|이|은|도|네)?\s|려고|까\W*$|\bdon['’]?t\b|\bdo not\b|\bnever\b|\bnot sure\b|\bwonder|\bwish\b|\bmaybe\b|\bshould i\b|\bmy (?:friend|neighbou?r|mom|dad|boss['’]s)\b|\bat their\b|\bhope\b|\bmight\b|\bconsider")


_OWES_LESS = lazy(rf"{NAME}(?:은|는)\s?{NUM}\s?(?:만\s?)?(?:빼|깎|덜|더 ?내|더 ?받)")


def _amounts(m: Marked, seg: str) -> List[Number]:
    return [m.numbers[c] for c in re.findall(NUM, seg)]


def _new_name(m: Marked, name: str) -> str:
    """What an item is to be called, or "" when it is no name."""
    name = re.sub(r"^(?:an?|the|some|for)\s+(?=\w)", "", m.plain(name).strip(" '\"‘’“”"), flags=re.IGNORECASE)
    return "" if not name or _NO_CALLED.match(name.lower()) or re.search(r"\d(?!\d?월)", name) and not re.search(r"[^\W\d_]", name) or len(name.split()) > 4 else name


def _new_said(m: Marked, p: str) -> str:
    """The item a clause says is new, in the words `lists.item` reads: "Apr at 1,600,000" is "Apr 1,600,000"."""
    p = m.plain(p).strip(" ,.")
    p = re.sub(r"^(?:(?:그리고|또|아 ?맞다|참|and|also|the)\s)+", "", p, flags=re.IGNORECASE)
    if m.job.skill.kind != lists.QUOTE:
        p = re.sub(r"\s*(?::|=|,(?=\s)| at| for| is| was| costs?|(?<=[가-힣])(?:은|는|이|가|도)(?=\s))\s*(?=[₩$]?\d[\d,.]*\s?[^\s\d,]*$)", " ", p)
    return re.sub(r"(?<=\d)(\s?[^\s\d,]{0,3}?)(?:이랑|랑|하고|과|와)\s", r"\1, ", p)


TURNS = lazy(r"올|늘|높|인상|줄|낮|내려|내리|내렸|깎|인하|감소|증가|\b(?:rais|increas|bump|up|lower|decreas|reduc|cut|down|drop|bring|trim)")


def how(t: str) -> Optional[relative.Said]:
    """How far or to what one value is moved in `t` (see goa.relative), whatever is said before it."""
    if re.search("[가-힣]", t):
        return relative.said(re.sub(rf"^{_WORK}", "", re.sub(_LEAD_KO, "", t)))
    return relative.said(re.sub(frames._OH, "", re.sub(rf"{frames._OH}{frames._POL}", "", t)))


def _clause(m: Marked, t: str, raw: str) -> Any:
    """What one clause does, or None when it is not read in full."""
    ko = bool(re.search("[가-힣]", t)) or not re.search("[a-z]", t)
    n_items, n_numbers = len(re.findall(NAME, t)), len(re.findall(NUM, t))
    body = re.sub(r"^\s*(?:(?:그리고|그럼|또|아|참|근데|그런데|and|then|also|please|now|so|ok(?:ay)?)[\s,]+)+", "", t).strip()
    own = _of_kind(m, t, raw, ko)
    if own is not None:
        return own
    if m.job.skill.kind == lists.SPLIT and _OWES_LESS.search(t):
        return None   # "준호는 5천원 빼줘": what that person owes, not what that person paid (see goa.workmore)
    if n_items == 1 and n_numbers <= 2:
        said = how(body)
        if said is not None and n_numbers <= 1:
            number = next(iter(_amounts(m, t)), None)
            if number is None and said.times is None or number is not None and said.times is not None:
                return None
            return Set(re.findall(NAME, t)[0], said, number)
        for pat in (*(frames._KO if ko else frames._EN), *((_EXTRA_KO[:3] if ko else _EXTRA_EN[:2]))) if n_numbers else ():
            hit = pat.match(t)
            if hit:
                g = hit.groupdict()
                was = g.get("w") or g.get("w0")
                if "%" in t:
                    return None
                return Set(g["l"] or g["l2"], _NEW, m.numbers[g["v"]], m.numbers[was] if was else None)
    if n_items and not n_numbers:
        for pat in _RENAME_KO if ko else _RENAME_EN:
            hit = pat.match(t)
            if hit:
                g = hit.groupdict()
                name = _new_name(m, raw[hit.start("name"):hit.end("name")])
                item = g.get("item") or g.get("item2")
                return Rename(item, name) if name and item and not m.items[item].field else None
        hit = (_DROP_KO if ko else _DROP_EN).match(t)
        if hit:
            names = next(v for k, v in hit.groupdict().items() if k.startswith("items") and v)
            marks = re.findall(NAME, names)
            return Drop(marks) if not any(m.items[c].field for c in marks) else None
    if n_items == 1:
        hit = (_SWAP_KO if ko else _SWAP_EN).match(t)
        if hit and n_numbers:
            k = next(k for k in ("item", "item2", "item3") if hit.groupdict().get(k))
            p = {"item": "p", "item2": "p2", "item3": "p3"}[k]
            return Swap(hit.group(k), _new_said(m, raw[hit.start(p):hit.end(p)]))
    if n_items <= 1:
        for pat in _ADD_KO if ko else _ADD_EN:
            hit = pat.match(t)
            if hit and (n_numbers or m.job.skill.kind == lists.SPLIT and pat is (_ADD_KO[0] if ko else _ADD_EN[1])):
                g = hit.groupdict()
                if n_items and not g.get("by"):
                    return None
                return Add(_new_said(m, raw[hit.start("p"):hit.end("p")]), g.get("by") or "", not re.search(r"앞|전|before", g.get("at") or "뒤"))
        hit = _ADD_APART.match(t) if ko and not n_items else None
        if hit:
            return Add(_new_said(m, raw[hit.start("name"):hit.end("name")] + " " + raw[hit.start("n"):hit.end("n")]))
    return None


# what is only said of one kind of list
_NONE_KO = {lists.SPLIT: lazy(rf"{_LEAD_KO}(?P<l>{NAME})(?:은|는|이|가)?\s?(?:돈(?:을|은)?\s?)?(?:하나도\s|아무것도\s|한 ?푼도\s)?(?:안|못) ?(?:냈[가-힣]*|낸 ?(?:걸|거|것)(?:으)?로\s?{_E}|냄){_END}"),
            listkinds.STOCK: lazy(rf"{_LEAD_KO}(?P<l>{NAME})(?:은|는|이|가|도)?\s?(?:이제\s|벌써\s)?(?:다\s|전부\s|모두\s|하나도\s)?(?:없(?:어|다|음|네|습니다|어요|네요)|떨어졌[가-힣]*|떨어짐|동났[가-힣]*|동남|품절[가-힣]*|소진됐[가-힣]*|바닥났[가-힣]*){_END}")}
_NONE_EN = {lists.SPLIT: lazy(rf"{frames._OH}(?P<l>{NAME}) (?:paid (?:nothing|zero)|(?:did not|didn['’]?t|never) (?:pay|put in|chip in)(?: anything| a thing| any of it)?|has(?:n['’]?t| not) paid(?: anything)?){_END}"),
            listkinds.STOCK: lazy(rf"{frames._OH}(?:(?:we|i)(?:['’](?:re|m)| are| am| have| ['’]ve)? (?:all |completely |fresh |now )?(?:out of|ran out of|run out of|have no more|have no)|there (?:are|is) no(?: more)?) (?:the |any )?(?P<l>{NAME})(?: left| any ?more| in stock)?{_END}|{frames._OH}(?:the )?(?P<l2>{NAME}) (?:is|are|has|have) (?:all |now |completely )*(?:gone|out|sold out|out of stock|run out){_END}")}
_JOINS_KO = lazy(rf"{_LEAD_KO}(?P<name>[가-힣A-Za-z]{{1,12}}?)(?:도|까지)\s?(?:같이\s?|함께\s?)?(?:껴|끼워|끼우|나눠|나누|내기로|포함|넣어|추가|참여|합류|낼){_E}{_END}")
_JOINS_EN = lazy(rf"{frames._OH}(?P<name>[A-Za-z]{{1,20}}) (?:is|was|will be) (?:splitting|sharing|joining|chipping in|in on|part of)(?: (?:it|this|the bill|us|with us|in|on it))*(?: too| as well| also)?{_END}|{frames._OH}{frames._POL}(?:add|include|count) (?P<name2>[A-Za-z]{{1,20}})(?: in)?(?: too| as well| also)?(?: (?:to|in) the (?:split|bill))?{_END}")
_HAVE = [lazy(rf"{_LEAD_KO}{_SOME}(?:은|는|이|가|도)?\s?(?:이미|벌써|집에)\s?(?:집에\s?)?(?:있[가-힣]*|샀[가-힣]*|사 ?뒀[가-힣]*|사 ?놨[가-힣]*){_END}"), lazy(rf"{frames._OH}(?:i|we)(?:['’]ve| have)? already (?:have|got|bought|have got) (?:the |some |any )?{_SOME}{_END}")]
_HAVE_ALL = lazy(rf"{_LEAD_KO}(?:이제\s)?(?:다|전부|모두|싹 ?다)\s?(?:샀|구매했|구입했|사 ?왔|담았|챙겼)(?:어요?|다|음|습니다|네|지)?{_END}|{frames._OH}(?:i|we)(?:['’]ve| have)? (?:already )?(?:bought|got|have|picked up|gotten) (?:everything|it all|all of (?:it|them)|them all|the whole list)(?: on the list| already| now)?{_END}")
_EVERYONE = lazy(r"\b(?:everyone|everybody|every(?: single)? (?:item|one|score|person|entry|student)|each (?:of them|item|one|person|score)|all of them|all (?:the )?(?:items|scores|entries|students)|all)(?:['’]s? score)?\b")


def _of_kind(m: Marked, t: str, raw: str, ko: bool) -> Any:
    """What is said of one kind of list in words of its own: nobody paid, nothing is left, one more shares, it is bought."""
    kind = m.job.skill.kind
    pat = (_NONE_KO if ko else _NONE_EN).get(kind)
    hit = pat.match(t) if pat else None
    if hit:
        return Set(hit.group("l") or hit.group("l2"), _NEW, Number(0, "0", ""))
    if kind == lists.SPLIT and not m.items and not m.numbers:
        hit = (_JOINS_KO if ko else _JOINS_EN).match(raw if not ko else t)
        if hit:
            k = "name" if hit.group("name") else "name2"
            name = raw[hit.start(k):hit.end(k)]
            if re.search("[가-힣]이$", name) and (ord(name[-2]) - 0xAC00) % 28:   # "지훈이도"
                name = name[:-1]
            return None if _NO_CALLED.match(name.lower()) or name.lower() in ("everyone", "she", "he", "who", "nobody", "우리", "누구", "나") else Add(f"{name} 0")
    if kind == listkinds.SHOPPING and not m.numbers:
        if not m.items and _HAVE_ALL.match(t):
            return Bought([])
        hit = _HAVE[0 if ko else 1].match(t)
        if hit:
            return Bought(re.findall(NAME, hit.group("items")))
    return None


# "점심을 13,000원으로 바꾸고 택시는 빼줘": the clauses, each with an ending of its own
_CUT = lazy(rf"(?<=고)[\s,]+(?=[^\s])|(?<=며)[\s,]+|[,;]\s*(?:그리고 |and |then |but )?(?=(?:the |my )?{NAME})|(?<=[^\d])[.!]\s+|;\s*| (?:and|then|and then|but) (?=(?:the |my )?{NAME}|(?:{_OFF_EN}|raise|lower|increase|decrease|reduce|change|set|make|add|include|take|cut|double) |{NUM} for )|\s그리고\s")
_STEMS = [(r"(?:바꾸|변경하|고치|수정하|하|맞추|잡|두|정하|되|바뀌)", "바꿔줘"), (r"(?:올리|오르|올라가|인상하|뛰)", "올려줘"), (r"(?:늘리|늘어나|늘이|늘|증가하)", "늘려줘"), (r"(?:높이|높아지)", "높여줘"), (r"(?:내리|내려가|인하하|떨어지)", "내려줘"), (r"(?:줄이|줄어들|줄|감소하)", "줄여줘"),
          (r"(?:낮추|낮아지)", "낮춰줘"), (r"(?:깎|깍|할인하|할인받)", "깎아줘"), (r"(?:빼|빠지|없|없애|지우|취소하|취소되|해지하|끊)", "빼줘"), (r"(?:제외하|제외되)", "제외해줘"), (r"(?:삭제하|제거하)", "삭제해줘"), (r"(?:더하|보태)", "더해줘"), (r"(?:추가하|추가되|넣|들어가|들어오|끼|끼우|포함하|생기)", "추가해줘")]
_ENDING = [(lazy(rf"(?P<to>(?:으로|로)\s?)?(?<![가-힣]안 )(?<!안 ){stem}(?:으)?$"), told) for stem, told in _STEMS]


def _told(seg: str) -> Optional[str]:
    """A clause that ends in the stem of its verb ("점심을 천원 올리") as the change it says ("점심을 천원 올려줘")."""
    s = seg.rstrip()
    if re.search(rf"{NUM}%?(?:이|이라|라|이었으|였으|이라고 하|라고 하|이라 치|라 치)?$", s):
        return re.sub(r"(?<=[\ue280-\ue37f])(?:이|이라|라|이었으|였으|이라고 하|라고 하|이라 치|라 치)?$", "이야", s)
    if re.search(rf"{NUM}(?:이|가|으로|로)?\s?(?:걸리|걸린다|들|나오|나온다|되|잡히)$", s):
        return re.sub(r"(?<=[\ue280-\ue37f])\D*$", "이야", s)
    hits = [(hit.start(), k, hit, told) for k, (pat, told) in enumerate(_ENDING) for hit in [pat.search(s)] if hit]
    if hits:   # the longest stem: "추가하" and not "하"
        _, _, hit, told = min(hits, key=lambda h: h[:2])
        return s[:hit.start()] + hit.group("to").rstrip() + " " + told if hit.group("to") else s[:hit.start()].rstrip() + " " + told
    return None


def _several(m: Marked, t: str, raw: str) -> Optional[List[Any]]:
    """What `t` does, one entry for each clause; None when a clause of it is not read."""
    one = _clause(m, t, raw)
    if one is not None:
        return [one]
    spots = [0]
    ends: List[int] = []
    for c in _CUT.finditer(t):
        ends.append(c.start())
        spots.append(c.end())
    ends.append(len(t))
    parts = [(t[a:b], raw[a:b]) for a, b in zip(spots, ends) if t[a:b].strip(" .,!?~")]
    if not 1 < len(parts) <= 12:
        return None
    out: List[Any] = []
    bare: List[int] = []
    ko = bool(re.search("[가-힣]", t))
    explicit = False
    verb = ""
    for k, (seg, r) in enumerate(parts):
        last = k == len(parts) - 1
        got = _clause(m, seg, r)
        if got is None and ko and re.search(r"[고며]\s*$", seg):
            stem = re.sub(r"[고며]\s*$", "", seg)
            told = _told(stem)
            if told is not None:   # the same length is not kept, so a new name is taken from the end of what is said
                got = _clause(m, told, m_raw(told, seg, r))
        if got is None and not ko and verb and re.match(rf"\s*(?:the |my )?{NAME} (?:by|to) ", seg):
            got = _clause(m, f"{verb} {seg.strip()}", f"{verb} {r.strip()}")
        if got is None and len(re.findall(NAME, seg)) == 1 and len(re.findall(NUM, seg)) == 1 and "%" not in seg:
            hit = (_EXTRA_KO[3] if ko else _EXTRA_EN[2]).match(seg)
            if hit:
                got = Set(hit.group("l"), _NEW, m.numbers[hit.group("v")])
                if re.search(rf"[:=→]|{NAME}(?:은|는| is| was| are| to) ?\s?{NUM}|{NUM}(?:이|였|으로|로)", seg):
                    explicit = True
                else:
                    bare.append(k)
        elif got is not None:
            explicit = True
        if got is None:
            return None
        lead = re.match(r"\s*(?:please )?(raise|lower|increase|decrease|reduce|cut|bump)\b", seg)
        verb = lead.group(1) if lead else verb
        out.append(got)
        if last and bare:
            how = got.how if isinstance(got, Set) else _NEW
            if how.op in (relative.UP, relative.DOWN):   # "점심 천원, 택시 오백원 올려줘": the verb at the end is said of each
                for b in bare:
                    out[b] = out[b]._replace(how=how)
            elif not explicit or not isinstance(got, Set):
                return None
    return out if explicit else None


def m_raw(told: str, seg: str, raw: str) -> str:
    """`told`, a clause put another way, with what stays of it as it was written."""
    k = 0
    while k < min(len(told), len(seg)) and told[k] == seg[k]:
        k += 1
    return raw[:k] + told[k:]


def paired(t: str) -> Optional[pairs.Rows]:
    """The two rows of names and values in `t` (see goa.pairs), when all else that is said is that they are to be so."""
    rows = pairs.read(t)
    if rows is None or "%" in re.sub(NUM + "%", "", t):
        return None
    if re.search("[가-힣]", t):
        return rows if re.match(rf"{_LEAD_KO}{frames._WHO}{_WORK}$", rows.before) and re.match(rf"(?:{frames._SAYS}){frames._ENDQ}", rows.after) else None
    return rows if re.match(rf"{frames._OH}{frames._POL}(?:{frames._PUT} )?(?:the |my |our |it (?:was|is|should be) )?$", rows.before) and re.match(rf"{frames._POLITE}{frames._EQ}", rows.after) else None


def _paired(m: Marked, t: str) -> Optional[List[Any]]:
    """The two rows of `t`, as one change each."""
    rows = paired(t)
    if rows is None:
        return None
    if not rows.even:
        return [Unclear(f"이름은 {len(rows.names)}개인데 값은 {len(rows.numbers)}개라 어느 값이 어느 것인지 알 수 없습니다. ‘{_first(m, 0)}, {_first(m, 1)}’처럼 하나씩 알려 주세요.",
                        f"There are {len(rows.names)} names and {len(rows.numbers)} values, so I can't tell which goes with which. Say them one by one.")]
    if "%" in t:
        return None
    return [Set(c, _NEW, m.numbers[n]) for c, n in zip(rows.names, rows.numbers)]


def _first(m: Marked, k: int) -> str:
    items = dict(m.job.skill.items)
    c = list(m.items.values())[k]
    n = list(m.numbers.values())[min(k, len(m.numbers) - 1)]
    return f"{items[c.i]} {n.said}"


# --- what-ifs -----------------------------------------------------------------------------------------------------------------------------
class Asked(NamedTuple):
    t: str           # the change it supposes
    raw: str
    rest: str        # what is asked of it


_LEADS_IF = r"^[^\w\ue000-\ue37f]*(?:(?:만약에?|만일|혹시|그럼|그러면|근데|그런데|음|어)\s)*"
_IF_KO = lazy(r"(?P<if>면(?:은|요)?(?=[\s,?？.!]|$)|(?:일|인|할|된|했을)\s?(?:때|경우)(?:에?는|에|엔)?(?=[\s,?？.!]|$)|\s?기준으로(?:는)?(?=[\s,?？.!]|$)|다고\s?(?:치면|하면|가정하면))")
_IF_EN = lazy(r"^\W*(?:(?:and|so|then|ok(?:ay)?|but|hmm|now)[\s,]+)*(?:what (?:happens|would happen|changes|would change|do we get|does it come to|would it (?:be|come to|look like|cost)|will it be|is it|is the total|would the total be|if|about)|how (?:about|much (?:is it|would it be|will it be)|would it (?:be|look|change)|does it (?:change|look)|if)|suppos(?:e|ing)|say|imagine|assum(?:e|ing)|let['’]s say|if|and if)"
             r"(?:,? (?:if|when|that|with|without))?\s+(?=\S)")
_TAIL_EN = lazy(r"(?:,\s*|[.?!]\s+)(?=(?:then )?(?:what|how|where|which|when|does|do|is|are|will|would|show|tell|give|calculate)\b)|\s(?=(?:then )?(?:what|how|where|which|when|show|tell)\b)")


def supposed(t: str, raw: str) -> Optional[Asked]:
    """The change a what-if supposes, in the words of a change, and what it asks."""
    if re.search("[가-힣]", t):
        found = [x for x in _IF_KO.finditer(t) if not re.search(r"려$", t[:x.start()])]
        if len(found) != 1:
            return None
        hit = found[0]
        head = re.sub(_LEADS_IF, lambda x: " " * len(x.group()), t[:hit.start()])
        told = _told(head.rstrip()) if hit.group("if").startswith(("면", "다고")) else re.sub(r"(?:이|가)?\s*$", "", head) + "이야"
        if told is None and hit.group("if").startswith("다고"):
            return None
        return Asked(told.lstrip(), m_raw(told, head, raw)[len(told) - len(told.lstrip()):], t[hit.end():]) if told else None
    lead = _IF_EN.match(t)
    if not lead:
        return None
    without = bool(re.search(r"without\s+$", lead.group()) or re.match(r"without ", t[lead.end():]))
    a = lead.end() + (8 if t[lead.end():].startswith("without ") else 0)
    cut = _TAIL_EN.search(t, a)
    b = cut.start() if cut else len(t)
    head, r = t[a:b].rstrip(" ?.!,"), raw[a:b].rstrip(" ?.!,")
    if without:
        return Asked("remove " + head, "remove " + r, t[b:])
    for pat, to in ((r"^(?:with )?(?P<x>.+?) (?:added|included|on top|thrown in|put in)$", "add {x}"), (r"^(?:i|we|you|they|someone) (?:were to |would |also )?(?P<x>.+)$", "{x}"), (r"^(?P<x>.+?) (?:is|are|was|were|gets?|got) (?:removed|dropped|cancell?ed|taken out|left out|gone|not there)$", "remove {x}"),
                    (r"^no (?P<x>.+)$", "remove {x}"), (r"^with (?P<x>.+)$", "{x}")):
        hit = re.match(pat, head)
        if hit:
            head, r = to.format(x=head[hit.start("x"):hit.end("x")]), to.format(x=r[hit.start("x"):hit.end("x")])
            break
    head2 = re.sub(rf"(?<=[\ue100-\ue1ff]) (?:were|was|became|becomes|cost|costs|took|takes|got|had|had been|turned out to be|ended up)(?: to be| at)? (?={NUM})", " is ", head)
    past = {"raised": "raise", "lowered": "lower", "dropped": "drop", "removed": "remove", "added": "add", "doubled": "double", "reduced": "reduce", "increased": "increase", "took": "take", "skipped": "skip", "changed": "change", "left": "leave", "made": "make", "renamed": "rename", "replaced": "replace", "cancelled": "cancel", "canceled": "cancel", "halved": "halve"}
    first = head2.split(" ")[0]
    if first in past and not re.match(NAME, first):
        head2 = past[first] + head2[len(first):]
    return Asked(head2, m_raw(head2, head, r) if head2 != head else r, t[b:])


_ASKING_KO = lazy(r"(?:그|이|총|전체|최종|전부|모두|다|또|좀|지금|한 ?달에?|매달|월|일 ?년에?|연간|결과|합계|총액|총합|금액|돈|값|비용|평균|종료일|끝|한 ?사람|한 ?명|인당|1인당|정산|순위|총점|점수|표|재고|열량|시간|기간|일정|원가|월급|급여|남는 ?돈|저축률)(?:은|는|이|가|을|를|의|도|만|당|에|로|으로)?")


def _only_asks(m: Marked, rest: str) -> bool:
    rest = re.sub(r"(?:언제|며칠에|몇 ?일에)\s?(?:쯤\s?)?(?:끝|종료|완료|마무리)[가-힣]*|(?:한|1) ?(?:달|년|해)(?:에|이면|간|동안)?(?![가-힣])", " ", rest)
    names = sorted({w.lower() for cid in m.job.skill.produces for w in m.job.skill.names(cid) if w}, key=len, reverse=True)
    for w in names:
        rest = rest.replace(w, " ")
    rest = " ".join(w for w in rest.split() if not _ASKING_KO.fullmatch(w.strip("?？.,!")))
    return not re.search(f"{NAME}|{NUM}", rest) and frames._only_asks(re.sub(r"\b(?:total|end|left|average|share|per person|it all|everything)\b|끝나[가-힣]*|남[아는을][가-힣]*|내[야면][가-힣]*|걸려[가-힣]*|모자라[가-힣]*", " ", rest))


# --- reading a message -------------------------------------------------------------------------------------------------------------------------
class Read(NamedTuple):
    m: Marked
    does: List[Any]
    supposed: bool
    rest: str


_REQUESTS = lazy(r"(?:줄래|주실래|줄 ?수|주시겠|주실 ?수|줄 ?거)|\b(?:can|could|would|will) (?:you|we|i)\b|\bplease\b|\bwould you mind\b|\bis it possible\b")
_QUESTION = lazy(r"[?？]|얼마|몇(?![가-힣]*월)|뭐(?:야|지|가)|어때|어떻게|언제|누가|왜|\b(?:what|how|which|who|when|why)\b")


def read(a: "Agent", text: str) -> Optional[Read]:
    """The change of one list `text` says, or supposes; None for any other message."""
    s = str(text)
    if not a.n or len(s) > MAX_CHARS or "\n" in s.strip() or not any(isinstance(j.skill, lists.ListSkill) for j in a._jobs()):
        return None
    jobs = a._jobs()
    low = " ".join(s.lower().split())
    m = mark(s, jobs)
    if m is None:
        return None
    if _others(a, low, m, jobs):
        return None
    supposes = supposed(m.t, m.raw)
    if supposes is not None:
        if _UNSURE.search(_OK_NOT.sub(" ", supposes.t)) or not _only_asks(m, supposes.rest):
            return None
        does = _paired(m, supposes.t) or _several(m, supposes.t, supposes.raw)
        return Read(m, does, True, supposes.rest) if does else None
    if _UNSURE.search(_OK_NOT.sub(" ", m.t)) or _QUESTION.search(m.t) and not _REQUESTS.search(m.t):
        return None
    if not m.items and len(m.numbers) == 1 and _EVERYONE.search(m.t):   # "add 5 points to everyone": what is done to one, done to each
        one = chr(0xE100)
        m.items[one] = Entry(m.job.skill.items[0][0], "", "")
        got = _clause(m, _EVERYONE.sub(one, m.t, 1), m.raw)
        if not isinstance(got, Set) or got.how.op == relative.TO:
            return None
        out = []
        for k, (i, _) in enumerate(m.job.skill.items):
            m.items[chr(0xE100 + k)] = Entry(i, "", "")
            out.append(got._replace(item=chr(0xE100 + k)))
        return Read(m, out, False, "")
    does = _paired(m, m.t) or _several(m, m.t, m.raw)
    return Read(m, does, False, "") if does else None


_HEADED = lazy(r"^[^:：\n]{1,30}[:：].*(?:\d.*,\s.*\d|\d.*;)")


def _others(a: "Agent", t: str, m: Marked, jobs: Sequence[Any]) -> bool:
    """Whether `t` may be about something else than the list: it names a value of other work, or begins a list."""
    if not m.items and (lists.read(t) is not None or _HEADED.match(t) and not re.match(r"^\W*(?:추가|하나 ?더|one more|also|another)", t)):
        return True
    if m.items:
        blank = m.t
    else:
        blank = t
    for j in jobs:
        if isinstance(j.skill, lists.ListSkill):
            if j is not m.job and any(re.search(_pattern(w), blank) for _, x in j.skill.items for w in _called(x)):
                return True
            continue
        if not isinstance(j.skill, specskill.SpecSkill):
            continue
        if j.skill.owns(blank) or any(len(w) > 1 and w.lower() not in specskill.UNITS and re.search(_pattern(w.lower()), blank) for i in j.skill.inputs for w in (j.skill.label(i["id"]), *j.skill.names(i["id"]))):
            return True
    if m.items or re.search(JOB, m.t):
        return False
    # nothing of the list is said: with other work beside it, it is not clear that a new item is meant for it
    return sum(1 for j in jobs if isinstance(j.skill, specskill.SpecSkill)) > 1 and not re.search(r"하나 ?더|추가|빠졌|빠뜨|깜|넣|\b(?:one more|forgot|add|include)\b", t)


# --- what it comes to ------------------------------------------------------------------------------------------------------------------------------
class Changed(NamedTuple):
    items: List[Tuple[int, str]]       # the items of the list after it
    claims: List[Claim]                # the new values
    names: Dict[int, str]              # new names


class _No(Exception):
    """Why nothing can be done as it is said: the text of the answer."""


def contradicts(said: relative.Said, label: str, was: Any, value: Any, say: Any) -> str:
    """What is told of "raise it to" a number below what it is."""
    up = said.way == relative.UP
    return say(f"{i18n.josa(label, '은/는')} 지금 {i18n.josa(i18n.number(was), '이라/라')} {i18n.josa(i18n.number(value), '으로/로')} {'올릴' if up else '줄일'} 수 없습니다. 바꾼 것은 없습니다. 맞는 값을 알려 주세요.",
               f"The {label} is {i18n.number(was)} now, so {i18n.number(value)} is no {'raise' if up else 'cut'}. Nothing was changed. Tell me the value you mean.")


def unfit(label: str, n: Number, say: Any) -> str:
    """What is told of "주유비 2시간": a number that counts something else than the item does."""
    said = n.said + ("%" if n.unit == "%" else "")
    return say(f"{i18n.josa(said, '은/는')} {i18n.josa(label, '으로/로')} 볼 수 없는 값이라 넣지 않았습니다. 바꾼 것은 없습니다.", f"“{said}” is no value of the {label}, so nothing was changed.")


def _value(m: Marked, e: Entry, s: Set, say: Any) -> Optional[Claim]:
    """The value an item gets, or None when the number is no value of it ("커피 3잔" in a list of what was spent)."""
    skill, state = m.job.skill, m.job.state
    p, n = skill.name + ".", s.number
    q, u = state.get(f"{p}q{e.i}"), state.get(f"{p}u{e.i}")
    plain = n is None or s.how.op in (relative.RATIO, relative.TIMES)
    if q is not None and u is not None:
        old = q if e.field == "q" else u if e.field == "u" else None
        money = n is not None and (n.unit in ("원", "won", "krw"))
        if old is None and plain:
            if s.how.op == relative.RATIO:
                return None
            raise _No(say(f"{i18n.josa(dict(skill.items)[e.i], '은/는')} 수량과 단가가 있어 어느 것인지 알 수 없습니다. ‘수량’이나 ‘단가’를 함께 말씀해 주세요. 바꾼 것은 없습니다.", f"{dict(skill.items)[e.i]} has a quantity and a unit price. Tell me which one. Nothing was changed."))
        if old is None:
            old = u if money else q if n.unit else None    # type: ignore[union-attr]
        if old is None:
            near = [c for c in (q, u) if type(c.value) in (int, float) and c.value / 10 < n.value < c.value * 10]   # type: ignore[union-attr]
            if len(near) != 1:
                raise _No(say(f"{dict(skill.items)[e.i]}의 수량인지 단가인지 알 수 없어 바꾸지 않았습니다. ‘{dict(skill.items)[e.i]} 수량 {i18n.number(n.value)}’처럼 알려 주세요.", f"I can't tell whether that is the quantity or the unit price of {dict(skill.items)[e.i]}, so nothing was changed. Say “{dict(skill.items)[e.i]} quantity {i18n.number(n.value)}”."))   # type: ignore[union-attr]
            old = near[0]
        if n is not None and not plain and (old is q and money or old is u and n.unit and not money):
            return None
    else:
        old = next((c for f in ("d" if skill.kind == lists.PLAN else "a") for c in [state.get(f"{p}{f}{e.i}")] if c is not None), None)
        if old is None or e.field:
            return None
    if type(old.value) not in (int, float):
        return None
    number = n.value if n is not None else None
    if n is not None and not plain and old is not q and old is not u:
        number = _fits(skill, state, e.i, n)
        if number is None:
            raise _No(unfit(old.label, n, say))
    if s.was is not None:
        was = s.was.value if old is q or old is u else _fits(skill, state, e.i, s.was)
        if was is None or not same_value(was, old.value):
            raise _No(say(f"{old.label}은 지금 {i18n.number(old.value)}입니다. {i18n.josa(s.was.said, '이/가')} 아니라서 바꾸지 않았습니다. {i18n.josa(n.said if n else '', '으로/로')} 바꾸려면 ‘{dict(skill.items)[e.i]} {n.said if n else ''}’처럼 다시 말씀해 주세요.".replace(f"{old.label}은", i18n.josa(old.label, "은/는")),
                          f"The {old.label} is {i18n.number(old.value)} now, not {s.was.said}, so nothing was changed. Say the new value alone to change it."))
    value = relative.moved(s.how, old.value, number)
    value = listask._rounded(value, old.value) if s.how.op in (relative.RATIO, relative.TIMES) else round(value, 6) if isinstance(value, float) else value
    value = int(value) if isinstance(value, float) and value.is_integer() else value
    label = old.label
    if relative.against(s.how, old.value, value):
        raise _No(contradicts(s.how, label, old.value, value, say))
    why = skill._outside(old.id, value)
    if why:
        if value < 0:
            raise _No(say(f"{i18n.josa(label, '은/는')} 지금 {i18n.number(old.value)}이라 그만큼 뺄 수 없습니다. 바꾼 것은 없습니다.", f"The {label} is only {i18n.number(old.value)}, so that much can't come off. Nothing was changed."))
        raise _No(" ".join([skill._why(old.id, i18n.number(value), *why), say("바꾼 것은 없습니다.", "Nothing was changed.")]))
    if skill.kind == lists.SPENT and lists.refund(dict(skill.items)[e.i]):
        value = -abs(value)
    return Claim(old.id, old.type, value, label=label)


_SAME_UNIT = {"그램": "g", "gram": "g", "grams": "g", "칼로리": "kcal", "calories": "kcal", "킬로": "kg", "킬로그램": "kg", "cup": "컵", "cups": "컵"}
_COUNTS = lazy(r"(?:개|대|명|장|권|병|잔|박스|상자|세트|벌|켤레|자루|통|팩|봉지|판|단|마리|그루|건|units?|pcs|pieces?|boxes|packs?|bottles?|loaves|sets?)")


def _fits(skill: Any, state: State, i: int, n: Number) -> Any:
    """The number as the value of item `i` counts it, or None when it counts something else."""
    unit, kind = n.unit, skill.kind
    if kind in (listkinds.AGENDA, listkinds.RECIPE, listkinds.WORKOUT, lists.PLAN):
        saved = state.get(f"{skill.name}.y{i}")
        unit_name = str(saved.value) if saved is not None and saved.value else ""
        target = quantity.measure("minute" if kind == listkinds.AGENDA else "day" if kind == lists.PLAN else unit_name)
        amounts = quantity.find(n.said)
        if target and len(amounts) == 1 and amounts[0].end == len(n.said):
            q = amounts[0]
            if kind == lists.PLAN and q.unit in ("주", "주일", "week", "weeks"):
                skill._seen(state)
                return quantity.scalar(q.number * (5 if skill._weekdays else 7))
            size = quantity.into(q, target)
            return quantity.scalar(size) if size is not None else None
    if kind == lists.PLAN:
        skill._seen(state)
        if unit in ("주", "주일", "week", "weeks"):
            return n.value * (5 if skill._weekdays else 7)
        return n.value if unit in ("", "일", "일간", "day", "days") else None
    if kind == listkinds.AGENDA:
        return n.value * 60 if unit in ("시간", "hour", "hours") else n.value if not unit or unit == "분" or unit.startswith("min") else None
    if kind in _MONEY:
        return n.value if unit in ("", "원", "won", "krw") else None
    if not unit:
        return n.value
    if kind in (listkinds.SCORE, listkinds.VOTE):
        return n.value if unit in ("점", "표") or re.match(r"point|pt|vote", unit) else None
    y = state.get(f"{skill.name}.y{i}")
    own = str(y.value).lower() if y is not None and y.value else ""
    unit = _SAME_UNIT.get(unit, unit)
    if own and _SAME_UNIT.get(own, own) == unit or _COUNTS.fullmatch(unit) and (not own or _COUNTS.fullmatch(own)):
        return n.value
    return None


def _changed(a: "Agent", r: Read, req: str, say: Any) -> Optional[Changed]:
    """The list after what the message says; None when a part of it fits no item."""
    m, skill = r.m, r.m.job.skill
    items = list(skill.items)
    claims: Dict[str, Claim] = {}
    names: Dict[int, str] = {}
    gone: List[int] = []
    for d in r.does:
        if isinstance(d, Unclear):
            raise _No(say(d.ko + " 바꾼 것은 없습니다.", d.en + " Nothing was changed."))
        if isinstance(d, Set):
            c = _value(m, m.items[d.item], d, say)
            if c is None or c.id in claims:
                return None
            claims[c.id] = c
            continue
        if isinstance(d, Bought):
            said_of = [m.items[c].i for c in d.items] or [i for i, _ in items]
            claims.update({f"{skill.name}.got{i}": Claim(f"{skill.name}.got{i}", ASSUMPTION, say("샀음", "bought"), label=say(f"{x} 구입", f"{x} bought")) for i, x in items if i in said_of})
            continue
        if isinstance(d, Drop):
            gone += [m.items[c].i for c in d.items]
            continue
        if isinstance(d, Rename):
            i = m.items[d.item].i
            if i in names or any(x.lower() == d.name.lower() for _, x in skill.items):
                return None
            names[i] = d.name
            continue
        said = d.said
        new = listing.new_items(said, skill) if re.search(r"\d", said) or skill.kind == lists.SPLIT else None
        if not new or any(x.name.lower() == y.lower() or _particle(x.name, y) for x in new for _, y in items) or any(_NO_ITEM.search(x.name) for x in new):
            return None
        if any(x.unclear for x in new) and skill.kind != lists.PLAN or len({x.name.lower() for x in new}) != len(new) or len(items) + len(new) > lists.MAX_ITEMS:
            return None
        # a second new item in one message takes the number after the first
        at = inquiry.Job(skill, _with(m.job.state, list(claims.values())), m.job.ref)
        spot = len(items)
        beside = d.item if isinstance(d, Swap) else d.beside
        if beside:
            spot = [i for i, _ in items].index(m.items[beside].i) + (1 if isinstance(d, Swap) or d.after else 0)
        put, more = listing.with_new(at, new, 0, (), req, a.lang)
        added = put[:len(new)]
        items[spot:spot] = added
        claims.update({c.id: c for c in more})
        if isinstance(d, Swap):
            gone.append(m.items[d.item].i)
    if any(i in gone for i in names) or any(int(re.sub(r"^\D*\d+\.\D+", "", cid) or 0) in gone for cid in claims):
        return None
    left = [(i, names.get(i, x)) for i, x in items if i not in gone]
    if not left:
        raise _No(say("마지막 항목이라 빼지 않았습니다. 목록에는 항목이 하나는 있어야 합니다.", "That is the last item, so I kept it: a list needs one."))
    return Changed(left, list(claims.values()), names)


_NO_ITEM = lazy(r"^(?:합계|총액|할인|부가세|예산|수량|단가|시작일?|종료일?|total|budget|discount|vat|tax|it|that|them|this|then|so)$|(?:으로|에서|에게|한테|까지|부터|보다)$|\b(?:me|you|i|we|us|he|she|they|remind|call|tell|email|text|meet|please|question|questions|thing|things|what|how)\b|\b(?:at|to|for|by|with|from|is|was)$", re.IGNORECASE)


def _particle(name: str, item: str) -> bool:
    """Whether a new name is an item there is with a particle behind it, or words around it: "인사에" is no new item."""
    n, x = name.lower(), item.lower()
    return bool(re.fullmatch(re.escape(x) + _J_AFTER, n)) or bool(re.fullmatch(rf"(?:the |my )?{re.escape(lists._singular(x))}s?(?: (?:at|to|for|by|with|from))?", n))


def _with(state: State, claims: Sequence[Claim]) -> State:
    trial = state.copy()
    for c in claims:
        trial.put(c.clone())
    return trial


def _head(job: Any, items: Sequence[Tuple[int, str]]) -> Claim:
    old = job.state.get(job.skill.name + ".items")
    return Claim(old.id, CONSTRAINT, ", ".join(x for _, x in items), label=old.label, source_ref=f"{job.skill.kind}:{' '.join(str(i) for i, _ in items)}")


_ELSE = lazy(r"[?？]|\d ?시(?!간)|알려|예약|회의|약속|뒤에|후에|전에|있다가|까지|얼마|이면|으면|라면|하면|\b(?:remind|in|after|before|until|if|when|at|meeting|call)\b")
_SOMEONE = lazy(r"\b(?:my|a|his|her|our) (?:friend|neighbou?r|brother|sister|mom|dad|cousin|coworker|colleague|roommate|uncle|aunt)s?\b.*\b(?:pays?|paid|spen[dt]s?|has|had|got|gets|said|says)\b")


def _apart(a: "Agent", text: str) -> Optional[Tuple[Any, str]]:
    """What is told of a sentence not read here that names one item and a number that is none of it ("세차 2시간 걸렸어", "my friend
    paid 5,000 for parking"): the readers after this one would take the number for the item's."""
    s = str(text)
    if not a.n or len(s) > MAX_CHARS or not re.search(r"\d", s) or _ELSE.search(s.lower()):
        return None
    jobs = a._jobs()
    if not any(isinstance(j.skill, lists.ListSkill) for j in jobs):
        return None
    m = mark(s, jobs)
    if m is None or len(m.items) != 1 or len(m.numbers) != 1 or "%" in m.t or _others(a, " ".join(s.lower().split()), m, jobs):
        return None
    e, n, state, skill = next(iter(m.items.values())), next(iter(m.numbers.values())), m.job.state, m.job.skill
    c = state.get(f"{skill.name}.{'d' if skill.kind == lists.PLAN else 'a'}{e.i}")
    if c is None or type(c.value) not in (int, float):
        return None
    say = inquiry._Words(a.lang)
    if _SOMEONE.search(s.lower()):
        return m.job, say("다른 사람의 이야기로 보고 바꾸지 않았습니다.", f"That is about someone else, so nothing was changed. To use it, say “change {dict(skill.items)[e.i]} to {n.said}”.")
    if not n.unit or _COUNTS.fullmatch(n.unit) and skill.kind != lists.SPENT or _fits(skill, state, e.i, n) is not None:
        return None
    return m.job, unfit(c.label, n, say)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """What a message about the items of a list gets; None for one that is not read in full."""
    r = read(a, text)
    say = inquiry._Words(a.lang)
    if r is None:
        no = _apart(a, text)
        return _refuse(a, text, no[1], no[0].ref) if no is not None else None
    job = r.m.job
    try:
        got = _changed(a, r, f"req.{a.n + 1}", say)
    except _No as e:
        return _refuse(a, text, str(e), job.ref, r.supposed)
    if got is None:
        return None
    if r.supposed:
        said = _outcome(a, r, got, say)
        return whatif._tell(a, text, said, job.ref, shut=got.items != list(job.skill.items)) if said else None
    return _store(a, text, job, got)


def _refuse(a: "Agent", text: str, said: str, ref: str, supposed: bool = False) -> List["Answer"]:
    a.n += 1
    offers.clear()
    _log.info("req.%d is about a list but cannot be done as said", a.n)
    a._now.weighed = True
    try:
        return notes.tell(a, text, a.n, "what-if" if supposed else "check", said, ref, **({whatif.CLOSED: "yes"} if supposed else {}))
    finally:
        a._now.weighed = False


def _store(a: "Agent", text: str, job: Any, got: Changed) -> Optional[List["Answer"]]:
    skill = job.skill
    if got.names and (len(got.names) > 1 or got.claims or len(got.items) != len(skill.items)):
        return None   # one new name is a change of its own
    a.n += 1
    n = a.n
    a._incoming = (f"req.{n}", text)
    a._now.decider = ""
    offers.clear()
    was, a._now.all_read = getattr(a._now, "all_read", False), True
    _log.info("req.%d: %d values and %d items of %s, however it was worded", n, len(got.claims), len(got.items), skill.name)
    try:
        if got.names:
            (i, name), = got.names.items()
            return listing.rename(a, text, n, job, i, name)
        if got.items != list(skill.items):
            return listing._commit(a, text, n, job, got.items, got.claims)
        return listask._correct(a, text, n, job, got.claims)
    finally:
        a._now.all_read = was


# --- the answer to a what-if ------------------------------------------------------------------------------------------------------------------------
_LEADS = ("end", "left", "share", "mean", "total", "net")


def _outcome(a: "Agent", r: Read, got: Changed, say: Any) -> Optional[str]:
    """What the list would come to, the result first, beside what it is."""
    job, skill = r.m.job, r.m.job.skill
    if skill.kind == listkinds.SHOPPING and re.search(r"합|\btotal\b", r.m.t):
        return None   # it has no total of its own (see goa.entryask)
    base = inquiry.done(job)
    trial = job.state.copy()
    claims = list(got.claims)
    other = got.items != list(skill.items)
    if not other and not got.names and all(base.restated(c) for c in claims):
        same = ", ".join(say.named(skill, base, c.id, c.value) for c in claims)
        return say(f"지금 값이 이미 {same}입니다. 저장된 값은 그대로입니다.", f"That is what it is now: {same}. Nothing stored was changed.")
    old = {c.id: base.get(c.id) for c in claims}
    trial = inquiry._finish(skill, base.copy()) if not claims else base.copy()
    trial.correct_all([c.clone() for c in ([_head(job, got.items)] if other or got.names else []) + claims])
    trial = inquiry._finish(skill, trial)
    then = skill.on(trial) if other or got.names else skill
    p = skill.name + "."
    rows = []
    for cid in then.produces:
        now, new = base.get(cid), trial.get(cid)
        if new is None or new.value is None or new.status != "confirmed":
            continue
        rows.append((cid, now.value if now is not None and now.status != "superseded" else None, new.value))
    if not rows:
        return None
    asked = [x for x in rows if any(w and w.lower() in r.rest for w in then.names(x[0]))]
    order = {p + k: n for n, k in enumerate(_LEADS)}
    lead = (asked or sorted((x for x in rows if x[0] in order), key=lambda x: order[x[0]]) or [x for x in rows if x[2] != x[1] and trial.get(x[0]).type == DECISION] or rows)[0]
    if skill.kind in (listkinds.RECIPE,):
        touched = {re.sub(r"^.*?(\d+)$", r"\1", c.id) for c in claims}
        lead = next((x for x in rows if x[0] == f"{p}s{next(iter(touched), '')}"), lead)
    name = lambda cid: frames._called(then, cid)  # noqa: E731
    shown = lambda cid, v: say.value(then, cid, v) + ("" if not inquiry._number(v) else frames._unit(then, cid))  # noqa: E731
    first = say(f"{i18n.josa(name(lead[0]), '은/는')} {shown(lead[0], lead[2])}입니다.", f"The {name(lead[0])} would be {shown(lead[0], lead[2])}.") if len(str(lead[2])) < 60 else f"{name(lead[0])}: {shown(lead[0], lead[2])}."
    what = [f"{(old[c.id].label if old[c.id] is not None else c.label)} {say.value(skill, c.id, old[c.id].value)} → {say.value(skill, c.id, c.value)}" if old.get(c.id) is not None else "" for c in claims]
    before, after = {i: x for i, x in skill.items}, dict(got.items)
    out = [x for i, x in before.items() if i not in after]
    came = [x for i, x in after.items() if i not in before]
    if out:
        what.append(say(f"{i18n.josa(', '.join(out), '을/를')} 뺌", f"without {i18n.join(out, 'en')}"))
    if came:
        what.append(say(f"{i18n.josa(', '.join(came), '을/를')} 넣음", f"with {i18n.join(came, 'en')}"))
    base_said = say(f"지금은 {shown(lead[0], lead[1])}입니다.", f"it is {shown(lead[0], lead[1])} now.") if lead[1] is not None and not same_value(lead[1], lead[2]) else say("지금과 같습니다.", "the same as now.")
    more = [x for x in rows if x[0] != lead[0] and x[1] is not None and not same_value(x[1], x[2]) and "." in x[0] and not re.search(r"\.[a-z]+\d+$", x[0])]
    more = sorted(more, key=lambda x: order.get(x[0], len(order)))[:4]
    tail = ", ".join(say.moved(then, trial, cid, w, v) for cid, w, v in more)
    if not other and not got.names:
        offers.put(skill.name, job.ref, [(c.id, c.value) for c in claims])
    lines = [first, say(f"가정: {', '.join(x for x in what if x)}. {base_said}", f"That supposes {', '.join(x for x in what if x)}; {base_said}")]
    if tail:
        lines.append(say(f"{tail}.", f"{tail}."))
    lines.append(frames._kept(say))
    if say.unfinished(job):
        lines.append(say.unfinished(job))
    return " ".join(lines)


def reads(a: "Agent", text: str) -> bool:
    """Whether `answer` would take `text` (see goa.taking)."""
    r = read(a, text)
    if r is None:
        return _apart(a, text) is not None
    try:
        return _changed(a, r, f"req.{a.n + 1}", inquiry._Words(a.lang)) is not None
    except _No:
        return True


__all__ = ["KINDS", "Marked", "answer", "mark", "read", "reads"]
