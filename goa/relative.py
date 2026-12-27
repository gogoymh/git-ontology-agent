"""Changes said against the value there is: "10개 늘려줘", "raise it by 10%", "두 배로", "절반으로 줄여줘".

"10개로 늘려줘" and "raise it to 10" name the new value: they are amounts, read by `specskill.bind_numbers`."""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Optional, Sequence, Tuple

from .patterns import lazy

UP, DOWN, ADD, TIMES, PERCENT, RATIO = "up", "down", "add", "times", "percent", "ratio"

_KO_UP = r"늘려|늘리|늘릴|늘렸|늘어|올려|올리|올릴|올렸|높여|높이|높일|인상|증가|더해|키워|키우|오르|오른|올랐|올라|뛰|상승|늘(?=$|면|어|었|[\s?])"
_KO_DOWN = r"줄여|줄이|줄일|줄였|낮춰|낮추|낮출|내려|내리|내릴|내렸|깎아|깎으|깎을|인하|감소|덜어|떨어|하락|빠지|빼(?= ?(?:줘|주|줄|고|자|야|면|서|도|$|[\s.,!?]))|뺄|뺐|줄(?=$|면|어|었|[\s?])"
_KO_POINT = r"%\s?p(?![a-z])|%\s?포인트|퍼센트\s?포인트|(?:percentage )?points?(?![a-z])"
_PERCENT = r"%|퍼센트|프로(?![가-힣]{2})|percent(?![a-z])"
_KO_AFTER = lazy(rf"\s*(?P<ratio>비율로\s*)?(?:만큼|정도|쯤|씩|을|를|만)?\s*(?:추가로\s*)?(?P<more>더|덜)?\s*"
                       rf"(?:(?P<up>{_KO_UP})|(?P<down>{_KO_DOWN})|(?P<less>싸게|적게|작게|짧게|낮게)"
                       rf"|(?P<add>추가)(?!로)|(?P<plain>많이|크게|길게|높게|넣|해|주세요|줘|$|[\s.!?]))")
_EN_UP = r"rais|increas|ris|go(?:es|ing)? up|went up|bump|grow|extend|add|up(?![a-z])"
_EN_DOWN = r"fall|go(?:es|ing)? down|went down|lower|reduc|decreas|cut|drop|shrink|trim|shorten"
_EN_VERB = lazy(rf"(?<![a-z])(?:(?P<up>{_EN_UP})|(?P<down>{_EN_DOWN}))[a-z]*")
_EN_MORE = lazy(r"\s*(?:(?P<up>more|extra|additional|higher)|(?P<down>fewer|less|lower))(?![a-z])(?!\s+or\b)")
_KO_ONE = lazy(r"(?<![가-힣])하나(?=(?:만|씩|를)?\s?(?:더|덜|추가|줄|늘|빼|뺄|올|내려))")
_TAKE_OFF = lazy(r"\s*off(?![a-z])")
_KO_TIMES = lazy(r"(?P<n>(?<![\d.])\d{1,9}(?:\.\d{1,6})?|두|세|네|다섯|열)\s?배(?=로|만큼|\s|$|[.!?]|늘|올|더|면|이면|가|이|인상|오르|뛰)")
_KO_N = {"두": 2, "세": 3, "네": 4, "다섯": 5, "열": 10}
_KO_HALF = lazy(r"(?:절반|(?<![가-힣])반)(?=\s?(?:$|으로|만|만큼|이면|이 ?되|줄|낮|깎|내))")
_EN_TIMES = lazy(r"(?<![a-z])(?:(?P<two>doubl(?:es|ed|e|ing)|twice)|(?P<three>tripl(?:es|ed|e|ing))"
                       r"|(?P<half>halv(?:es|ed|e|ing)|in half|by half|half)|(?P<n>(?<![\d.])\d{1,9}(?:\.\d{1,6})?)\s?(?:times|x))(?![a-z])")
_BREAK = lazy(r"[,;!?\n]|\.(?:\s|$)|그리고|\band\b|\bbut\b")
_TO = lazy(r"(?<![a-z])(?:to|at|under|below|within|of|from|over|above|than)\s*[₩$]?\s*$")


class Change(NamedTuple):
    cid: str       # the input it changes; "" when the message does not say which
    op: str        # up, down: by `amount`; add: up, or the first amount there is; times: `amount` of it; percent: asked about (see `resolve`); ratio
    amount: Any    # signed for percent and ratio
    start: int
    end: int
    words: str


class Hit(NamedTuple):
    start: int
    end: int
    cid: str
    unit: bool     # a word for what a number counts ("개", "원"), not a name


def _named(t: str, start: int, end: int, hits: Sequence[Hit], unit: Optional[Hit]) -> str:
    """The input a change at `start:end` is about: the nearest name in its clause, before it first, else its unit."""
    before = [h for h in hits if not h.unit and h.end <= start and not _BREAK.search(t[h.end:start])]
    after = [h for h in hits if not h.unit and h.start >= end and not _BREAK.search(t[end:h.start])]
    for near in ([before[-1]] if before else []), after[:1]:
        if near:
            same = {h.cid for h in hits if not h.unit and (h.start, h.end) == (near[0].start, near[0].end)}
            return near[0].cid if len(same) == 1 else ""
    if unit is not None:
        same = {h.cid for h in hits if (h.start, h.end) == (unit.start, unit.end)}
        return unit.cid if len(same) == 1 else ""
    return ""


def find(t: str, numbers: Sequence[Tuple[int, int, Any]], hits: Sequence[Hit], percents: Sequence[str]) -> List[Change]:
    """The relative changes `t` (lowercased) asks for. `numbers` are (start, end, value) of the amounts in it, `hits`
    where it says a name or a unit of an input, `percents` the inputs that are percentages themselves."""
    out: List[Change] = []
    taken: List[Tuple[int, int]] = []
    if any(not h.unit for h in hits):  # "수량 하나 줄여줘", "하나만 더 추가해줘"
        numbers = [*numbers, *((m.start(), m.end(), 1) for m in _KO_ONE.finditer(t) if not any(a < m.end() and m.start() < b for a, b, _ in numbers))]
    for pat in (_KO_TIMES, _KO_HALF, _EN_TIMES):
        for m in pat.finditer(t):
            g = m.groupdict()
            if pat is _KO_HALF or g.get("half"):
                by = 0.5
            elif g.get("two"):
                by = 2
            elif g.get("three"):
                by = 3
            else:
                by = _KO_N.get(g["n"]) or float(g["n"])
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            out.append(Change(_named(t, m.start(), m.end(), hits, None), TIMES, by, m.start(), m.end(), m.group()))
            taken.append((m.start(), m.end()))
    for start, end, value in numbers:
        if value is None or value < 0 or any(a < end and start < b for a, b in taken):
            continue
        rest = t[end:]
        point = re.match(r"\s*(?:" + _KO_POINT + ")", rest)
        percent = None if point else re.match(r"\s*(?:" + _PERCENT + ")", rest)
        unit = None
        stop = end
        if point or percent:
            stop = end + (point or percent).end()
            itself = re.match(r"\s*of itself(?![a-z])", t[stop:])
        else:
            unit = next((h for h in hits if h.unit and h.start >= end and not t[end:h.start].strip()), None)
            if unit is not None:
                stop = unit.end
            else:  # a counting word that names no input here: "10 % ", "5 units"
                name = next((h for h in hits if h.start >= end and not t[end:h.start].strip()
                             and re.search(r"[a-z]", t[h.start:h.end])), None)
                stop = name.end if name is not None else end
        op = ""
        ratio = False
        if percent and itself:
            ratio, stop = True, stop + itself.end()
        after = _KO_AFTER.match(t, stop) if re.search(r"[가-힣]", t[stop:stop + 24]) else None
        if after:
            ratio = bool(after.group("ratio"))
            more = after.group("more")
            if after.group("up"):
                op = UP
            elif after.group("down") or after.group("less") and more:
                op = DOWN
            elif more:
                op = DOWN if more == "덜" else UP
            elif after.group("add"):
                op = ADD
        lead = t[max(0, start - 80):start]
        clause = re.split(r"[,;!?\n]|\.\s|\band\b|\bbut\b", lead)[-1]
        if not op:
            tail = _EN_MORE.match(t, stop) or _EN_MORE.match(t, end) or (
                _EN_MORE.match(t, end + percent.end()) if percent else None)
            verb = None
            for verb in _EN_VERB.finditer(clause):
                pass
            if tail and not re.search(r"\b(?:no|not|or|than)\s*$", clause) and not re.match(r"\s+(?:than|or)\b", t[tail.end():]):
                op = UP if tail.group("up") else DOWN
                stop = max(stop, tail.end())
            elif verb is not None and not _TO.search(clause) and (
                    re.search(r"(?<![a-z])by\s*(?:about |around |another )?$", clause)
                    or (percent or point) and not re.search(r"\bto\b", clause[verb.end():])
                    or verb.group().startswith("add")):
                op = ADD if verb.group().startswith("add") else UP if verb.group("up") else DOWN
            elif not percent and re.search(r"\b(?:take|takes|taking|knock)\s*(?:another )?[₩$]?\s*$", clause) and _TAKE_OFF.match(t, stop):
                op, stop = DOWN, _TAKE_OFF.match(t, stop).end()
            else:  # "10% 올린" said the other way round: "by 10%" with the verb after it
                late = re.match(r"\s*(?:increase|raise|cut|decrease|reduction|drop)(?![a-z])", t[stop:]) if percent else None
                if late:
                    op = UP if re.match(r"\s*(?:increase|raise)", late.group()) else DOWN
        if not op:
            continue
        cid = _named(t, start, end, hits, unit)
        amount, words = value, t[start:stop].strip()
        if percent:
            amount = value if op != DOWN else -value
            op = PERCENT if cid in percents and not ratio else RATIO
        elif point and cid not in percents:
            continue  # points of something that is no percentage: read as it was before
        out.append(Change(cid, op, amount, start, stop, words))
        taken.append((start, stop))
    return sorted(out, key=lambda c: c.start)


def resolve(change: Change, current: Any) -> Any:
    """The value `change` asks for, from the `current` one."""
    if change.op in (UP, ADD):
        return current + change.amount
    if change.op == DOWN:
        return current - change.amount
    if change.op == TIMES:
        return current * change.amount
    return current * (100 + change.amount) / 100


def as_points(text: str, change: Change) -> str:
    """The message with a percentage said as points: "금리를 10%p 올려줘"."""
    return _swap(text, change, "%p")


def as_ratio(text: str, change: Change) -> str:
    """The message with a percentage said as a part of the value there is: "금리를 10% 비율로 올려줘"."""
    return _swap(text, change, "% 비율로" if re.search(r"[가-힣]", text) else "% of itself")


def _swap(text: str, change: Change, unit: str) -> str:
    said = text[change.start:change.end]
    return text[:change.start] + re.sub(r"\s*(?:" + _PERCENT + r")\s*$", unit, said, flags=re.IGNORECASE) + text[change.end:]


# --- one clause about one name -------------------------------------------------------------------------------------------------
# A clause with its name and its number replaced by one mark each (see goa.frames) is read here whole: "by how much" or "to how much".
TO = "to"
_I, _N = "[\ue100-\ue1ff]", "[\ue280-\ue37f]"
_UPS = r"(?:올려|올리|올릴|올렸|올랐|올라|오른|오르|늘려|늘리|늘릴|늘렸|늘었|늘어|늘여|높여|높이|높일|높였|더해|더하|더했|더할|더 ?넣|인상|증가|증액|추가|보태|보탰|얹|키워|키우|키울|플러스|가산)"
_DOWNS = r"(?:내려|내리|내릴|내렸|낮춰|낮추|낮출|낮췄|줄여|줄이|줄일|줄였|줄었|줄어|깎아|깎|깍아|빼|뺄|뺐|덜어|덜자|인하|감소|감액|떨어|차감|할인|삭감|마이너스)"
_ENDS_KO = (r"[가-힣]{0,6}(?:\s?(?:줘요?|주세요|주라|주시고|줄래요?|주실래요?|줄 ?수 ?있[가-힣]{1,3}|주시겠[가-힣]{1,3}|봐요?|부탁[가-힣]{0,5}|할게요?|할래요?|하자|합시다|돼요?|됩니다|드려요?|바랍니다|바람))?[\s.!~?？]*$")
_OF_KO = r"(?:의)?\s?(?:값|금액)?(?:은|는|이|가|을|를|도|만|에서|에다가?|에|한테서?|에게서?)?\s?"
_BY_KO = r"(?:만큼만?|정도만?|쯤만?|씩만?|만|을|를|어치)?\s?(?:(?:더|추가로|또|좀|다시|그냥)\s?)*"
_AS_KO = r"(?:\s?(?:맞춰|해|바꿔|변경|고쳐|수정|잡아|적용|조정|하|두|가)" + _ENDS_KO + r"|\s?(?:이|이었|였|입|이에|예|임|요|다|야|네|이네|이죠|죠)[가-힣]{0,4}[\s.!~]*$|[\s.!~?？]*$)"
_KO_SAID = [
    (lazy(rf"{_I}{_OF_KO}(?:좀 |약 |최대 )?{_N}(?:까지|으로|로)(?:만|까지)?\s?(?:더 ?|좀 ?|다시 ?|조금 ?)*(?:(?P<up>{_UPS})|(?P<down>{_DOWNS})){_ENDS_KO}"), TO),
    (lazy(rf"{_I}{_OF_KO}(?:좀 )?(?:(?P<up>{_UPS})|(?P<down>{_DOWNS}))서\s{_N}(?:까지|으로|로)?{_AS_KO}"), TO),
    (lazy(rf"{_I}{_OF_KO}{_N}(?P<p>%)?{_BY_KO}(?:(?P<up>{_UPS})|(?P<down>{_DOWNS})){_ENDS_KO}"), "by"),
    (lazy(rf"{_N}(?P<p>%)?{_BY_KO}{_I}{_OF_KO}(?:(?P<up>{_UPS})|(?P<down>{_DOWNS})){_ENDS_KO}"), "by"),
    (lazy(rf"{_I}{_OF_KO}{_N}(?P<p>%)?(?:만큼만?|정도만?|만|을|를)?\s?(?:(?P<up>더|추가로)|(?P<down>덜))(?:\s?(?:해|넣|줘|주|하|부탁|필요)" + _ENDS_KO + r"|\s?(?:이요|요)?[\s.!~]*$)"), "by"),
    (lazy(rf"{_I}{_OF_KO}(?P<half>절반|반)(?:으로|만|만큼|을)?(?:\s?(?:{_DOWNS}|해|하|바꿔|만들|뚝){_ENDS_KO}|[\s.!~]*$)"), "times"),
    (lazy(rf"{_I}{_OF_KO}(?:(?P<k>두|세|네|다섯|열)|(?P<n>{_N}))\s?배(?:로|만큼|가|나)?(?:\s?(?:{_UPS}|해|하|바꿔|만들|나왔|나옴|됐|되|돼|뛰|커){_ENDS_KO}|[\s.!~]*$)"), "times"),
]
_THE_EN = r"(?:(?:the|my|our|his|her|their) )?"
_ENDS_EN = r"(?:,? ?(?:please|pls|now|instead|thanks|thank you|for me|then|too|as well|in total|from (?:now|here) on|from what it (?:is|was)))*[\s.!?]*$"
_UPV = r"(?:raise[sd]?|increase[sd]?|bump(?:s|ed)?|lift|boost|hike|grow|extend|jack|push|up)"
_DOWNV = r"(?:lower(?:s|ed)?|decrease[sd]?|reduce[sd]?|cut|cuts|drop(?:s|ped)?|trim|shave|shorten|slash|shrink)"
_MORE_EN, _LESS_EN = r"(?:more|higher|longer|bigger|larger|greater|extra)", r"(?:less|lower|shorter|smaller|fewer|cheaper)"
_EN_SAID = [
    (lazy(rf"(?:(?P<up>{_UPV})|(?P<down>{_DOWNV})) {_THE_EN}{_I}(?: up| down| back)? (?:all the way )?to {_N}{_ENDS_EN}"), TO),
    (lazy(rf"(?:bring|take|move|get|push|turn|put) {_THE_EN}{_I} (?:back )?(?:(?P<up>up)|(?P<down>down)) to {_N}{_ENDS_EN}"), TO),
    (lazy(rf"{_THE_EN}{_I} (?:(?P<up>went up|goes up|go up|is up|rose|increased|grew|climbed|jumped)|(?P<down>went down|goes down|go down|is down|fell|decreased|dropped|shrank)) to {_N}{_ENDS_EN}"), TO),
    (lazy(rf"(?:(?P<up>{_UPV})|(?P<down>{_DOWNV})) {_THE_EN}{_I}(?: up| down)? by (?:another |an extra |about )?{_N}(?P<p>%)?(?: {_MORE_EN}| {_LESS_EN})?{_ENDS_EN}"), "by"),
    (lazy(rf"(?:(?P<up>{_UPV})|(?P<down>{_DOWNV})) {_THE_EN}{_I}(?: up| down)? {_N}(?P<p>%){_ENDS_EN}"), "by"),
    (lazy(rf"(?:bring|take|move|get|push|turn|put) {_THE_EN}{_I} (?:(?P<up>up)|(?P<down>down)) (?:by )?(?:another )?{_N}(?P<p>%)?{_ENDS_EN}"), "by"),
    (lazy(rf"(?P<up>add|put|tack|throw) (?:another |an extra |an additional )?{_N}(?P<p>%)?(?: more| extra)? (?:to|on|onto|on to|into|in) {_THE_EN}{_I}{_ENDS_EN}"), "by"),
    (lazy(rf"(?P<down>take|knock|shave|cut|trim|get|drop|subtract|deduct|remove|lop) (?:another )?{_N}(?P<p>%)? (?:off(?: of)?|from|out of|away from) {_THE_EN}{_I}{_ENDS_EN}"), "by"),
    (lazy(rf"(?:make|give|have|set|let) {_THE_EN}{_I}(?: be)? (?:another |an extra )?{_N}(?P<p>%)? (?:(?P<up>{_MORE_EN})|(?P<down>{_LESS_EN})){_ENDS_EN}"), "by"),
    (lazy(rf"{_THE_EN}{_I} (?:is|was|should be|needs to be|has to be|needs|costs?|will be|gets?|takes?|took|got)? ?(?:actually |now |another )?{_N}(?P<p>%)? (?:(?P<up>{_MORE_EN})|(?P<down>{_LESS_EN})){_ENDS_EN}"), "by"),
    (lazy(rf"{_THE_EN}{_I} (?:has |have )?(?:(?P<up>went up|gone up|goes up|go up|is up|was up|rose|rises|increased|increases|grew|grows|climbed|jumped)|(?P<down>went down|gone down|goes down|go down|is down|was down|fell|falls|decreased|decreases|dropped|drops|shrank)) (?:by )?(?:another )?{_N}(?P<p>%)?{_ENDS_EN}"), "by"),
    (lazy(rf"{_N}(?P<p>%)? (?:(?P<up>{_MORE_EN})|(?P<down>{_LESS_EN})) (?:for|on|to|in) {_THE_EN}{_I}{_ENDS_EN}"), "by"),
    (lazy(rf"(?:cut|slash|reduce|slice|split|drop|bring|take) {_THE_EN}{_I}(?: down)? (?P<half>in half|by half|to half)(?: of what it (?:is|was))?{_ENDS_EN}|(?P<half2>halve) {_THE_EN}{_I}{_ENDS_EN}|{_THE_EN}{_I} (?:has |was |is |got )?(?:(?P<half3>halved)|cut (?P<half4>in half)){_ENDS_EN}"), "times"),
    (lazy(rf"(?:(?P<two>double)|(?P<three>triple)) {_THE_EN}{_I}{_ENDS_EN}|{_THE_EN}{_I} (?:has |have |was |is )?(?:(?P<two2>doubled|doubles|twice as (?:much|many|long|high))|(?P<three2>tripled|triples)){_ENDS_EN}|make {_THE_EN}{_I} (?P<two3>twice as (?:much|many|long|high|big)|double){_ENDS_EN}"), "times"),
]


class Said(NamedTuple):
    op: str        # TO, UP, DOWN, TIMES or RATIO (the number is a percentage of the value there is)
    way: str       # UP or DOWN where a new value is told with a direction: "줄여서 30만원"
    times: Any     # for TIMES; None when the number in the clause says it


def said(clause: str) -> Optional[Said]:
    """Whether a clause of one marked name moves its value by the number in it, or to it; None when it says neither in full."""
    for pat, kind in _KO_SAID if re.search("[가-힣]", clause) else _EN_SAID:
        m = pat.match(clause)
        if m is None:
            continue
        g = m.groupdict()
        way = UP if g.get("up") else DOWN if g.get("down") else ""
        if kind == TO:
            return Said(TO, way, None)
        if kind == "by":
            return Said(RATIO if g.get("p") else way, way, None)
        if any(g.get(k) for k in ("half", "half2", "half3", "half4")):
            return Said(TIMES, DOWN, 0.5)
        if g.get("n"):
            return Said(TIMES, UP, None)
        return Said(TIMES, UP, _KO_N[g["k"]] if g.get("k") else 2 if g.get("two") or g.get("two2") or g.get("two3") else 3)
    return None


def moved(s: Said, current: Any, number: Any) -> Any:
    """The value `s` asks for, from the `current` one and the number said."""
    if s.op == TO:
        return number
    if s.op == TIMES:
        return current * (number if s.times is None else s.times)
    if s.op == RATIO:
        return current * (100 + (number if s.way == UP else -number)) / 100
    return current + number if s.op == UP else current - number


def against(s: Said, current: Any, value: Any) -> bool:
    """Whether the direction said ("올려서") and the new value contradict each other."""
    return s.op == TO and (s.way == UP and value <= current or s.way == DOWN and value >= current)
