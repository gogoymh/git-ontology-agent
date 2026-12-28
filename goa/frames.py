"""The ways of putting things: one place that reads what is said of the work there is, however it is worded.

    수량 잘못 말했네. 30이야 / can you set the quantity to 30?      a correction: which value, what it was, what it is now
    수량 30 기준으로는 합계가 얼마야? / say the quantity is 30, ...   a what-if: worked out, never stored
    수량 10일 때와 20일 때 합계 비교해줘                              several values of one input, side by side
    합계가 50만원이 되려면 수량은 얼마여야 해?                          the value that makes a result
    수량에 따라 합계가 어떻게 변해? / how does the total depend on ...   a row for each value around the one there is
    어떤 조건으로 계산한 거야? / what did you assume?                  what was said, and what is a default
    누가 정했어? / 뭐가 제일 중요해? / remind me of the total            short questions

Every name and number of the work is first replaced by one mark, so a pattern here is the wording alone: no work and no input is
named in this module, and a new spec is read like the others. A correction is taken only when a pattern matches the whole message;
a question only when every word beside the marks is a word of asking. Anything else is left to the readers after this one."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, links, lists, log, offers, relative, seek, settled, several, specskill, speech, tables, whatif
from .ontology import CONFIRMED, DECISION, PROGRESS, REQUEST, Claim, State, link_id, same_value
from . import quantity, restated
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("frames")
entries = later("entries")     # the same for the items of a list
entryask = later("entryask")   # and what is asked of them
MAX_CHARS = 240      # a longer message says more than one thing
NAME, NUM, JOB = "[\ue100-\ue1ff]", "[\ue280-\ue37f]", "[\ue000-\ue03f]"


# --- marks --------------------------------------------------------------------------------------------------------------------------
class Ref(NamedTuple):
    """What a name can stand for."""
    job: Any
    cid: str
    given: bool          # an input, not a result


class Number(NamedTuple):
    value: Any
    said: str            # as it was written, with its unit
    unit: str


class Marked(NamedTuple):
    t: str
    names: Dict[str, List[Ref]]
    numbers: Dict[str, Number]
    works: Dict[str, List[Any]]
    said: Dict[str, str]         # each name as it was written


_UNIT_KO = "원|퍼센트|프로|개월|시간|명|개|건|주일|주|일|년|달|분|대|장|권|병|박스|편|쪽|회|번|층|통|평|살|세|월"
_EDGE = r"(?=$|[^0-9a-z가-힣]|(?:이|가|은|는|을|를|으|로|의|인|일|라|만|도|에|야|예|였|네|입|정|기|짜|씩|와|과|랑|하|부|까|면|마|임|지|죠|말|아|맞|요|대|때))"


def _vocabulary(jobs: Sequence[Any]) -> Tuple[Dict[str, List[Ref]], Dict[str, List[Ref]]]:
    """Names -> what they stand for, and the same for one word of a longer name."""
    out: Dict[str, List[Ref]] = {}
    short: Dict[str, List[Ref]] = {}

    def put(word: Any, ref: Ref, label: bool = False) -> None:
        w = " ".join(str(word or "").lower().split())
        for x in {w, re.sub(r"\s*\([^)]*\)", "", w), w.replace(" ", "") if re.search("[가-힣]", w) else w}:
            if x and (label or x not in specskill.UNITS) and not x.isdigit() and (len(x) > 1 or x == str(word).lower() or w.startswith(x + "(")) and ref not in out.setdefault(x, []):
                out[x].append(ref)

    for job in jobs:
        skill = job.skill
        if not isinstance(skill, SpecSkill) or isinstance(skill, lists.ListSkill):   # known here to be told apart, read elsewhere
            for c in job.state:
                if c.type not in (REQUEST, PROGRESS) and "#" not in c.id and skill.names(c.id):
                    for w in (c.label, *skill.names(c.id)):
                        put(w, Ref(job, c.id, c.id not in skill.produces))
            continue
        for i in skill.inputs:
            put(skill.label(i["id"]), Ref(job, i["id"], True), True)   # "hours", "days": a unit elsewhere, a name here
            for w in (*skill.names(i["id"]), *skill.called(i["id"])):
                put(w, Ref(job, i["id"], True))
        for cid in skill.produces:
            for w in skill.names(cid):
                put(w, Ref(job, cid, False), True)
    for job in jobs:   # "합계" for "합계 금액", "total" for "grand total": a word of one result's name, where it is no name itself
        if not _readable(job):
            continue
        parts = {}   # type: Dict[str, List[str]]
        for cid in job.skill.produces:
            if inquiry._number(getattr(job.state.get(cid), "value", None)):
                for name in job.skill.names(cid):
                    words = re.sub(r"\s*\([^)]*\)", "", name.lower()).split()
                    for w in (words if re.search("[가-힣]", name) else words[-1:]) if len(words) > 1 else ():
                        if len(w) > 1 and w not in specskill.UNITS and w not in out and w not in ("year", "month", "day", "it", "that", "this", "them") and not job.skill.owns(w) and cid not in parts.setdefault(w, []):
                            parts[w].append(cid)
        for w, cids in parts.items():
            decided = [c for c in cids if job.state.get(c).type == DECISION]
            if len(cids) == 1 or len(decided) == 1:
                short.setdefault(w, []).append(Ref(job, (cids if len(cids) == 1 else decided)[0], False))
    for w in [w for w in (*out, *short) if w[-1] in "와과" and w[:-1] in out]:   # "몸무게와" of "몸무게와 키로 본 …": the name and a particle
        out.pop(w, None)
        short.pop(w, None)
    return out, short


def _spots(words: Sequence[str], t: str, whole: Any = ()) -> Iterator[Tuple[int, int, str]]:
    """Where `t` says one of `words`, the longest first; what is found leaves no letter for a shorter one."""
    left = t
    for w in sorted((w for w in words if w in t or w[-1] == "y" and w[:-1] + "ies" in t), key=lambda w: (-len(w), w)):
        if w.isascii() or re.search(r"^[a-z]", w):
            many = "" if not re.search(r"[a-z]{3}$", w) or w in specskill.UNITS else "(?:e?s)?" if w[-1] != "y" else "|" + re.escape(w[:-1]) + "ies"
            pat = r"(?<![a-z0-9])(?:" + re.escape(w) + many + ")" + (r"(?![a-z0-9])" if re.search(r"[a-z0-9]$", w) else "")
        else:
            pat = r"(?<![가-힣])" + re.escape(w) + (r"(?=(?:은|는|이|가|을|를|만|도|의|에|로|으로|와|과|랑|하고|별로?|마다)?(?:$|[^가-힣]))" if len(w) == 1 or w in whole else "")
        if w in specskill.UNITS:
            pat = r"(?<!\d)(?<!\d )" + pat   # not the unit of a number
        for m in re.finditer(pat, left):
            yield m.start(), m.end(), w
        left = re.sub(pat, lambda m: "\0" * len(m.group()), left)


def mark(text: str, jobs: Sequence[Any]) -> Optional[Marked]:
    """`text` with its names and numbers replaced; None when a number in it is no single number."""
    t = " ".join(str(text).lower().split())
    names, short = _vocabulary(jobs)
    works = {}   # type: Dict[str, List[Any]]
    for job in jobs:
        for w in {*getattr(job.skill, "triggers", ()), str(getattr(job.skill, "kind_title", "") or "").lower()}:
            if w and w not in names:
                works.setdefault(w, []).append(job)
    short = {w: refs for w, refs in short.items() if w not in works}
    names.update(short)
    measures = [m for j in jobs for m in restated.measured(j.skill).values()]
    amounts = [q for q in quantity.find(t) if any(quantity.fits(q, m) for m in measures) and quantity.MONEY not in q.kinds]
    located = list(_spots([*names, *works], t, short))
    amounts = [q for q in amounts if not any(a <= q.start and q.end <= b and b - a > q.end - q.start
               and any(not ref.given for ref in names.get(w, ())) for a, b, w in located)]
    spots = []
    for a, b, w in located:
        overlaps = [q for q in amounts if q.start < b and a < q.end]
        if not overlaps or (w in ("시속", "속도") and all(q.start == a and "speed" in q.kinds for q in overlaps)):
            spots.append((a, b, w, None))   # type: List[Tuple[int, int, str, Any]]
    blank = list(t)
    for a, b, _, _ in spots:
        blank[a:b] = "·" * (b - a)
    left = "".join(blank)
    units = {str(w).lower() for j in jobs for i in getattr(j.skill, "inputs", ()) for w in (*i.get("units", ()), *i.get("convert", ()), *(k for k in i.get("keywords", ()) if k.lower() in specskill.UNITS)) if w}
    unit = re.compile(r"\s?(%p?|won\b|krw\b|percent\b|(?:years?|months?|weeks?|days?|hours?|people|units?|pcs)\b|" + "|".join(re.escape(u) + (r"\b" if u.isascii() and u.isalpha() else "") for u in sorted({*units, *_UNIT_KO.split("|")}, key=len, reverse=True)) + ")" + _EDGE)
    for q in amounts:
        if q.sizes and not (q.start and t[q.start - 1] in "-−"):
            start = next((b for a, b, _, _ in spots if a == q.start and b < q.end), q.start)
            spots.append((start, q.end, "", Number(quantity.scalar(q.number) if q.number is not None else None, q.said, q.unit)))
    for n in specskill._tokens(left):
        a, b = n.start, n.end
        if any(q.start < b and a < q.end for q in amounts):
            continue
        if n.value is None or n.value != n.value or n.currency not in ("", "KRW") or a and left[a - 1] in "-−" and left[a - 2:a - 1] != "-":
            return None
        while a and left[a - 1] in "₩":
            a -= 1
        u = unit.match(left, b)
        if u and not (u.group(1) == "일" and re.match(r" ?(?:때|경우)", left[u.end():])):   # "30일 때": 30 it is, and no day
            b = u.end()
        spots.append((a, b, "", Number(n.value, t[a:b].strip(), (u.group(1) if u and b == u.end() else "") or ("원" if n.currency else ""))))
    out, last = [], 0      # type: List[str], int
    got = Marked("", {}, {}, {}, {})
    for a, b, w, n in sorted(spots, key=lambda s: s[0]):
        if a < last:
            continue
        table, first = (got.numbers, 0xE280) if n is not None else (got.names, 0xE100) if w in names else (got.works, 0xE000)
        if len(table) > 40:
            return None
        c = chr(first + len(table))
        table[c] = n if n is not None else names[w] if w in names else works[w]   # type: ignore[index]
        got.said[c] = w
        out.append(t[last:a] + c)
        last = b
    out.append(t[last:])
    return got._replace(t="".join(out))


# --- corrections, in Korean -----------------------------------------------------------------------------------------------------------
_J = r"(?:은|는|이|가|을|를|도|만)?"
_TO = r"(?:으로|로)"
_SORRY = r"(?:아+|맞다|맞아|어|음+|앗|헉|참|아차|아이고|아니야?|아니다|아냐|근데|그런데|그럼|그러면|그리고|미안(?:한데|해요?|합니다|하지만)?|죄송(?:한데요?|합니다만?|해요|하지만)|잠깐만?|잠시만요?|저기요?|혹시|이제|그냥|일단|실은|사실은?|정정|수정|다시)"
_SEEN = r"(?:(?:다시|방금|지금|잘|자세히)\s)?(?:보니까?|생각해 ?보니까?|확인해 ?보니까?|확인하니까?|알고 ?보니까?|계산해 ?보니까?|찾아 ?보니까?)"
_LEAD = rf"^[\s\-•*·]*(?:(?:{_SORRY}|{_SEEN})[\s,.!~]+){{0,4}}"
_WHO = (r"(?:(?:우리\s)?(?:고객|거래처|손님|클라이언트|사장|대표|팀장|부장|과장|상사|담당자|본사|업체|회사|상대방|재무팀|영업팀)(?:님|사|측|쪽)?(?:이|가|께서|에서|은|는)\s)?")
_WORK = rf"(?:{JOB}(?:서|표)?(?:에서|의|은|는|에)?[\s,:]*)?"
_MID = rf"(?:\s?(?:{_SORRY}|{_SEEN}|값(?:을|은|이|만)?|이번엔|정확히(?:는)?|오늘부터|지금부터|앞으로)(?=[\s,{NUM[1:-1]}])[\s,]*)*"
_ADV = r"(?:(?:다시|새로|좀|한 ?번만?|빨리|얼른|그냥|바로|전부|전체|결과|표|이제|꼭)\s?)"
_ACT = (r"(?:(?:변경|수정|정정|업데이트|설정|적용|반영|재계산|계산|산출|산정|조정|갱신|입력|처리|진행|정리|교체|세팅|셋팅)(?:을|를|만)?(?:\s?(?:다시|좀|한 ?번))?\s?(?:해|하여)?|바꿔|바꾸어|고쳐|맞춰|잡아|올려|내려|늘려|줄여|낮춰|높여|해|뽑아|돌려|넣어|써|구해|내|봐|놔|둬)")
_GIVE = (r"(?:줘요?|주세요|주십시오|주라|주시겠어요|주실래요?|주실 ?수 ?있(?:어요?|나요|을까요)|주시면 ?(?:돼요?|됩니다|좋겠(?:어요?|습니다|네요?)|감사하겠(?:어요?|습니다))|줄래요?|줄 ?수 ?(?:있|없)(?:어요?|나요?|을까요?|니|습니까)|주면 ?(?:돼요?|좋겠(?:어요?|다|습니다|네요?)|고맙겠(?:어요?|다|습니다))"
         r"|달래요?|달랍니다|달라(?:고)?(?:\s?(?:했어요?|하네요?|합니다|해요?|하셨어요?|하십니다|하셔요?|하시네요?|하더라고요?|요청했어요?))?|드려요?|드리세요|드리자|보자|봐요?|야 ?(?:해요?|돼요?|합니다|됩니다|겠(?:어요?|다|네요?|습니다))|부탁(?:해요?|드려요?|드립니다|합니다|할게요?)?)")
_WANT = (r"(?:할게요?|하자|합시다|할래요?|하고 ?싶(?:어요?|은데요?|습니다|네요?)|(?:했|바꿨|고쳤|잡았|맞췄)으면 ?(?:좋겠(?:어요?|습니다|네요?|다|는데요?)|해요?|합니다)|하는 ?(?:게|걸로|것으로) ?(?:좋겠(?:어요?|습니다|네요?|다)|할게요?|하자|해 ?(?:줘|주세요))|바꾸자|바꿀게요?|바꿀래요?|바꾸고 ?싶(?:어요?|은데요?|습니다)|고칠게요?|갈게요?|가자|가죠|가주세요"
         r"|(?:변경|수정|정정|업데이트|조정|반영|적용|재계산)(?:이요|요|할게요?|하자|합니다|해요?|합시다|바랍니다|바람|부탁(?:해요?|드려요?|드립니다|합니다)?)?|부탁(?:해요?|드려요?|드립니다|합니다|할게요?)?)")
_REQ = rf"(?:{_ADV}{{0,3}}(?:{_ACT}(?:서|고)?\s?{_ADV}{{0,2}}){{0,3}}(?:{_GIVE}|{_WANT}|(?<=해)요?|(?<=[꿔쳐춰아어려여])|(?<=다시)요?|(?<=새로)))"
_BE = r"(?:이|가)?\s?(?:이야|야|이에요|예요|이예요|입니다|이었어요?|였어요?|이었습니다|였습니다|이었네요?|였네요?|이네요?|네요?|인데요?|이지|지|이죠|죠|이었지|였지|이었죠|였죠|임|이요|요|이다|다|맞아요?|맞습니다|맞네요?|맞는 ?(?:거|것|걸) ?같(?:아요?|습니다|네요?)|인 ?(?:거|것) ?같(?:아요?|습니다|네요?))"
_WRONG = (r"(?:잘못 ?(?:말했|말씀드렸|적었|썼|넣었|입력했|됐|되었|알려 ?줬|알려 ?드렸|봤|계산했|불렀)(?:네요?|어요?|습니다|다|는데요?|음|지|고)?|잘못(?:이야|이에요|됨)?|틀렸(?:어요?|네요?|습니다|다|는데요?|음|고)|틀려요?|틀린 ?(?:것|거|듯) ?같?(?:아요?|네요?|습니다)?|오타(?:야|예요|였어요?|네요?|입니다|가 ?났(?:어요?|네요?))?|실수(?:야|예요|였어요?|했어요?|했네요?|네요?|입니다)?|아니(?:야|에요|네요?|었어요?|고)|정정(?:할게요?|합니다|해요?|하면)?|고칠게요?)")
_NOT = r"(?:이|가|은)?\s?(?:아니고요?|아니라|말고요?|대신(?:에)?)"
_END = r"[\s.!~]*$"
_ENDQ = r"[\s.!~?？]*$"
L, V = rf"(?P<l>{NAME})", rf"(?P<v>{NUM})"
_AGAIN_L = rf"(?:(?P<l2>{NAME}){_J}\s?)?"
_SAYS = rf"(?:{_BE}|{_TO}\s?{_REQ}?|인 ?(?:걸로|것으로|거로)\s?{_REQ}?)"

_KO = [
    lazy(rf"{_LEAD}{_WHO}{_WORK}{L}(?:의)?{_J}\s?{_MID}{V}(?:{_TO}|인 ?(?:걸로|것으로|거로))\s?{_REQ}{_ENDQ}"),
    lazy(rf"{_LEAD}{_WHO}{_WORK}{L}(?:의)?{_J}\s?{_MID}{V}(?:{_BE}|{_TO}|인 ?(?:걸로|것으로|거로)){_END}"),
    lazy(rf"{_LEAD}{_WORK}{L}{_J}\s?{_MID}{_WRONG}[\s,.!~]+{_MID}{_AGAIN_L}{_MID}{V}{_SAYS}?{_ENDQ}"),
    lazy(rf"{_LEAD}{_WORK}{L}{_J}\s?(?P<w>{NUM})(?:{_TO}|이라고|라고)?\s?잘못\s?[가-힣]{{1,8}}[\s,.!~]+{_MID}{_AGAIN_L}{_MID}{V}{_SAYS}?{_ENDQ}"),
    lazy(rf"^[\s\-•*·]*{_WORK}{L}{_J}\s?(?:[-=]+>|→|➜|⇒|[:：=])\s?{V}{_SAYS}?{_END}"),
    lazy(rf"{_LEAD}{_WORK}{L}{_J}\s?{_MID}(?P<w>{NUM})\s?(?:[-=]+>|→|➜|⇒|에서)\s?{V}{_SAYS}?{_ENDQ}"),
    lazy(rf"{_LEAD}{_WHO}{_WORK}{L}{_J}\s?{_MID}(?P<w>{NUM}){_NOT}[\s,.]*{_MID}{V}{_SAYS}?{_ENDQ}"),
    lazy(rf"{_LEAD}{_WHO}{_WORK}{L}{_J}\s?{_MID}{V}(?:{_BE}|{_TO}\s?{_REQ}?)?[\s,.]+(?P<w>{NUM})(?:이|가)?\s?(?:아니고요?|아니라|말고요?|아니(?:야|에요)|아닙니다|아님){_END}"),
    lazy(rf"{_LEAD}{_WHO}{V}{_TO}\s{L}{_J}\s?{_REQ}{_ENDQ}"),
]
# What the readers after this one have always read: it is left to them unless a word in it begins other work.
_PLAIN = lazy(rf"^{NAME}(?:을|를|은|는)?\s?{NUM}(?:으로|로)?\s?(?:바꿔|변경해|수정해|고쳐|해)?\s?(?:줘|주세요)?[\s.!~]*$|^(?:please )?(?:change|set|update|make) (?:the )?{NAME} (?:to )?{NUM}(?: please)?[\s.!]*$|^(?:the )?{NAME} (?:is )?{NUM}[\s.!]*$")

# --- corrections, in English ------------------------------------------------------------------------------------------------------------
_OH = (r"^[\s\-•*·]*(?:(?:oh|ok(?:ay)?|sorry|oops|whoops|ah|uh|um|hmm|wait|actually|no|nope|hey|hi|hello|so|and|also|then|now|well|please|pls|my bad|my mistake|i think|i meant(?: to say)?|i mean|correction|on second thought|turns out|it turns out|looks like|apologies|i was wrong|let me correct that)[\s,.!:\-–]+){0,4}")
_POL = (r"(?:(?:(?:can|could|would|will) (?:you|u|ya|we|i) (?:please |pls |kindly |just )?(?:have )?|would you mind |do you mind |would you be able to |is it possible to |would it be possible to |(?:i|we)(?:['’]d| would) (?:like|love|prefer) (?:you )?to |(?:i|we) (?:want|need|have) (?:you )?to |let['’]?s |let us |please |pls |i['’]?ll |go ahead and |just )(?:please |pls )?){0,2}")
_PUT = r"(?:set|change|make|update|put|switch|move|adjust|correct|fix|edit|modify|revise|raise|lower|increase|decrease|reduce|bump|drop|have|keep|use|enter|try|setting|changing|making|updating|putting|switching|moving|adjusting|correcting|fixing|raising|lowering|having|using)"
_THE = r"(?:(?:the|my|our|that|this|an?|its?) )?"
_IT = r"(?:it(?:['’]?s| is| was| should be| should have been| must be| needs to be| ought to be)|that(?:['’]?s| is| should be)|should be|make (?:it|that)|i meant|i mean|the (?:right|correct|actual|real) (?:one|value|number|figure) is|use|please use|change it to|set it to)"
_POLITE = r"(?:,? ?(?:please|pls|now|instead|thanks|thank you|thx|for me|then|if you can|if possible|if that['’]s ok(?:ay)?|and (?:redo|rerun|recalculate|recompute|update) (?:it|that|this|everything|the numbers)))*"
_REDO = r"(?:recalculate|recompute|re-?run|re-?do|re-?work|redo|run|do|work|calculate|compute|try|figure)(?: (?:it|this|that|everything|the (?:numbers?|calculation|math|figures?|whole thing)))?(?: out)?(?: (?:again|over|once more))?"
_V_EN = rf"(?P<v>{NUM})(?: (?:actually|really))?"
_NOT_EN = rf"(?:(?:,? ?(?:not|instead of|rather than|and not)|,? was) (?:{_THE})?(?P<w>{NUM}))?"
_E = r"[\s.!]*$"
_EQ = r"[\s.!?]*$"
_ON = rf"(?: (?:for|in|of|on) (?:the |this |that |my )?{JOB})?"
_EN = [
    lazy(rf"{_OH}{_POL}{_PUT} {_THE}{L}(?: value| number| figure)?{_ON}(?: from (?P<w0>{NUM}))?(?: (?:to be|to|at|as|be|into))?[ =]\s?{_V_EN}{_NOT_EN}{_ON}{_POLITE}{_EQ}"),
    lazy(rf"{_OH}(?:that was |i (?:gave|used|had|typed|said|put) )?(?:the |a )?(?:wrong|incorrect|bad) {L}(?: there| before)?[\s,.;:!\-–]+(?:and |but )?(?:{_IT} )?{_V_EN}{_NOT_EN}{_POLITE}{_E}"),
    lazy(rf"{_OH}(?:i|we|you) (?:(?:got|had|typed|entered|said|put|wrote|have|gave) {_THE}{L}(?: in)? (?:wrong(?:ly)?|incorrect(?:ly)?|down wrong|off)|(?:mistyped|misread|misstated|mixed up|messed up|botched) {_THE}(?P<l2>{NAME}))[\s,.;:!\-–]+(?:and |but |so )?(?:{_IT} )?{_V_EN}{_NOT_EN}{_POLITE}{_E}"),
    lazy(rf"{_OH}{_POL}{_REDO} (?:with|using|for|at|assuming) {_THE}{L}(?: (?:at|of|as|set to|changed to|to|being|is))?[ =]\s?{_V_EN}{_NOT_EN}{_POLITE}{_EQ}"),
    lazy(rf"{_OH}(?:(?:i|we)(?:['’]d| would) (?:like|love|prefer)|(?:i|we) (?:want|need)|(?:the |our )?(?:client|customer|boss|manager|buyer) (?:wants|needs|asked for)) {_THE}{L} (?:to be|to|at|as|set to|changed to|to become) {_V_EN}{_NOT_EN}{_POLITE}{_E}"),
    lazy(rf"{_OH}{_THE}{L}(?: value| number| figure)?{_ON} (?:is|are|was|should be|should have been|should read|should say|must be|needs to be|has to be|ought to be|will be|comes to|goes to|to) (?:now |actually |really |supposed to be |meant to be )?{_V_EN}(?: now)?{_NOT_EN}{_POLITE}{_E}"),
    lazy(rf"{_OH}{_THE}{L}(?: i gave(?: you)?| i said)? (?:is|was|were|are|looks) (?:wrong|incorrect|off|mistyped|a typo|a mistake|not right)[\s,.;:!\-–]+(?:and |but |so )?(?:{_IT} )?{_V_EN}{_NOT_EN}{_POLITE}{_E}"),
    lazy(rf"^[\s\-•*·]*{_THE}{L}\s?(?:[-=]+>|→|➜|⇒|[:=])\s?{_V_EN}{_POLITE}{_E}"),
    lazy(rf"^[\s\-•*·]*{_THE}{L}[:\s]\s?(?P<w>{NUM})\s?(?:[-=]+>|→|➜|⇒)\s?{_V_EN}{_POLITE}{_E}"),
    lazy(rf"{_OH}{_POL}(?:use|take|put|enter|go with|try) {_V_EN} (?:for|as) {_THE}{L}{_POLITE}{_EQ}"),
    lazy(rf"{_OH}{_THE}{L}(?: (?:is|was))?,? (?:is )?not (?P<w>{NUM})[\s,.;]+(?:but |it['’]?s |it is )?{_V_EN}{_POLITE}{_E}"),
]


class Change(NamedTuple):
    name: List[Ref]
    value: Number
    was: Optional[Number]


def _change(m: Marked) -> Optional[Change]:
    if not m.names or not m.numbers or len(m.names) > 2 or len(m.numbers) > 2 or _UNSURE.search(m.t):
        return None
    for pat in (_KO if re.search("[가-힣]", m.t) or not re.search("[a-z]", m.t) else _EN):
        hit = pat.match(m.t)
        if hit:
            g = hit.groupdict()
            if g["l"] and g.get("l2") and m.names[g["l2"]] != m.names[g["l"]]:
                return None
            was = g.get("w") or g.get("w0")
            return Change(m.names[g["l"] or g["l2"]], m.numbers[g["v"]], m.numbers[was] if was else None)
    return None


_UNSURE = lazy(r"말까|고민|않|마세요|지 ?마|\bdon['’]?t\b|\bnever\b|\bwonder")


# --- questions ----------------------------------------------------------------------------------------------------------------------------
# A condition: a name and its value, or values. What follows says that it is only supposed.
_AS_KO = (rf"(?:(?:일|인)\s?(?:때|경우|시)(?:에는|에|엔|는|라면|이면)?|\s?기준(?:으로)?(?:는|은|에서는?)?(?:\s?(?:하면|보면|계산하면|잡으면))?|(?:이|이라|라)?면(?:은|요)?|(?:이)?라고\s?(?:하면|치면|가정하면|가정할 ?때|보면|했을 ?때|칠 ?때)|(?:이)?라 ?치고|(?:이었|였)(?:으면|다면|을 ?때)"
          rf"|{_TO}(?:만|까지)?\s?(?:가정|계산|설정|변경|수정|조정|적용)?\s?(?:하|치|잡|바꾸|두|놓|올리|내리|늘리|줄이|낮추|높이|맞추|되|바뀌|보|정하|넣)?(?:으면|면|ㄴ다면|는다면|었을 ?때|을 ?때|고 ?보면)|{_TO}\s?(?:했|바꿨|잡았|가정했|계산했|바뀌었|변경했|올렸|내렸)(?:을 ?때|다면|으면)(?:는|은)?|{_TO}\s?(?:할|바꿀|잡을|가정할|계산할) ?(?:때|경우)(?:는|에는|엔)?|{_TO}\s?(?:한|된|바꾼)다면|{_TO}\s?(?:가정(?:하고|해서)|치고|놓고(?: ?보면)?))")
_ONE_KO = lazy(rf"{L}(?:의)?{_J}\s?{V}{_AS_KO}")
_SEP_KO = r"(?:(?:(?:일|인)\s?(?:때|경우)|(?:이|이라)?면|\s?기준)?\s?(?:이랑|랑|와|과|하고|및|이나|나|또는|아니면|그리고|vs\.?|대|[,/·])\s?|(?:일|인)\s?(?:때|경우)\s)"
_MANY_KO = lazy(rf"(?P<l>{NAME})(?:의|별)?{_J}\s?(?P<all>{NUM}(?:{_SEP_KO}(?:{NAME}{_J}\s?)?{NUM})+)(?:{_AS_KO}(?:의)?|\s?각각|{_TO}|을|를|의|이|가)?")
_ONE_EN = lazy(rf"{_THE}{L}(?: value)?(?: (?:is|are|was|were|be|became|becomes|of|at|to be|to|goes to|went to|equal to|equals|being|set to|had been|gets to|changed to|raised to|rose to|dropped to|fell to))?[ =]\s?{V}")
_MANY_EN = lazy(rf"(?:between |both |for |with |at )*{_THE}(?P<l>{NAME})(?: value)?(?: (?:is|was|were|of|at|to|being|set to|between|values|values of))*[ =:]\s?(?P<all>{NUM}(?:(?:, (?:and |or )?| (?:and|or|vs\.?|versus|against|to|with) |/)(?:(?:with |at |of )?{_THE}{NAME}(?: (?:of|at|is|was|being))? )?(?:of |at )?{NUM})+)")
_GOAL_KO = lazy(rf"(?P<p>{NAME}){_J}\s?(?:딱\s|정확히\s)?(?P<v>{NUM})(?:이|가|을|를|{_TO})?\s?(?:되|나오|만들|맞추|맞춰지|달성하|찍|채우|하|받으|남기|이)(?:게\s?하|도록\s?하|게\s?만들)?(?:으)?려면|(?P<p2>{NAME}){_J}\s?(?P<v2>{NUM})(?:이|가)?\s?(?:되는|나오는|되게 ?하는|되게 ?만드는|나오게 ?하는)\s(?=.*{NAME})")
_GOAL_EN = lazy(rf"\b(?:gives?|makes?|gets?|needed|need|reach(?:es)?|hits?|bring(?:s)?|results? in|leads? to|yields?|for|to get|to reach|to hit|to have|so that|means?|puts?)\b(?: me| us)? {_THE}(?P<p>{NAME})(?: (?:of|to be|to|at|is|be|comes? to|equals?|exactly))*[ =]\s?(?:exactly )?(?P<v>{NUM})")
_ALONG_KO = lazy(rf"{L}(?:에 ?따라서?(?:는|도)?|에 ?따른|별로?|마다|이? ?변할 ?때(?:마다)?|{_J}\s?(?:바꾸면|바뀌면|변하면|달라지면|바꿔 ?가(?:며|면서)|바꾸면서|바꿀 ?때(?:마다)?|바뀔 ?때(?:마다)?|변할 ?때(?:마다)?|달라질 ?때(?:마다)?|변화에 ?따라서?|변화에 ?따른|변경에 ?따른))")
_ALONG_EN = lazy(r"\bsensitiv(?:e|ity)\b|\bdepend(?:s|ing|ent)?\b|\bvar(?:y|ies|ying)\b|\bchang(?:es|ing|e)\b|\baffects?\b|\bmoves?\b|\bas a function of\b|\bfor different\b|\bfor (?:various|several|a range of)\b|\bfor each\b|\bper\b|\bby\b|\bacross\b|\binfluences?\b|\brelat(?:es?|ed|ionship)\b|\bimpacts?\b|\brespond\b")

_ASK_KO = lazy(r"(?:(?:만약|만일|혹시|가령|예를|들어|들면|그럼|그러면|그때|이때|그런데|근데|총|대략|좀|지금|현재|결과|값|금액|숫자|수치|다|나|날까|같이|함께|한번|한|번|각각|모두|서로|둘|셋|중|사이|간|의|것|거|게|걸|때|경우|조건|기준|얼마씩|약|정확히|나란히|그걸|이걸|어느|쪽|및|수|있|없|있게|어떤|하나씩|여러|최종|표|표로|추이|변화|변동|차이|비교|관계|영향|흐름|그래프|정도|범위)(?:은|는|이|가|을|를|의|도|만|로|으로|에|에서|과|와|이랑|랑|면|인지|이야|야|예요|이에요)?(?:요)?"
               r"|(?:얼마|몇|어떻게|어때|어떨|어떤|뭐|뭔|무엇|무슨|차이|비교|계산|정리|알려|보여|말해|궁금|나와|나오|나올|나왔|나온|나는|나요|날까|나니|나지|달라|달라지|바뀌|바뀔|변하|변해|변할|변화|변동|늘어|줄어|오르|내리|커지|작아|만들|뽑아|그려|구해|뜨|떠|필요)[가-힣]{0,7}|(?:돼|되|될|됩|됐|된|해|하|할|합|한|있|줘|주|줄|봐|볼|싶|여야|이어야|이야|야|인가|일까|일지|은|는|이|가|을|를|의|면|요|으로|로|에|도)(?:[가-힣]{0,4}))")
_ASK_EN = frozenset(("what what's whats what’s which how how's much many is are was be been would will does do did can could should i i'd i’d we we'd you u me us my our your it its it's that this there the a an of to at in on for with and or if then now when so "
                     "come comes came out look looks like end ends up get gets show tell give let know see please pls compare comparison versus vs between difference differ differs different apart side by each every row table chart list as from than more less higher lower both two "
                     "result results value values number figure amount happen happens suppose supposing supposed say assume assuming imagine given hypothetically let's lets case under were being become becomes became instead turn turns work works mean means need needs needed have has must "
                     "take takes make makes gives get exactly around about just only change changes changing depend depends depending vary varies varying affect affects move moves function various several range across per relate relates relationship influence influences impact impacts respond "
                     "sensitive sensitivity want wanted wondering curious display put compute calculate thanks thank ok okay hey hi also same new current reach hit bring brings yield yields lead leads were had going be break down using use").split())


def _only_asks(t: str) -> bool:
    """Whether what is left of a question, its marks and conditions taken out, is made of words of asking."""
    t = re.sub(rf"(?:{NAME}|{NUM}|{JOB})(?:에서|에는|에|의|은|는|이|가|을|를|도|만|과|와|랑|이랑|별|서|으로|로|일|이면)*(?![가-힣])", " ", t)
    for w in re.findall(r"[가-힣]+|[a-z]+(?:['’][a-z]+)?", t):
        if not (_ASK_KO.fullmatch(w) if re.search("[가-힣]", w) else w in _ASK_EN or w.replace("’", "'") in _ASK_EN):
            _log.debug("no question frame: %r is no word of asking", w)
            return False
    return True


_IF_EN = lazy(r"\b(?:if|suppose|supposing|assum(?:e|ing)|say|imagine|given|with|at|for|when|were|under|using|hypothetically|had)\b")
_ASKS_EN = lazy(r"\?|\b(?:what|how|tell me|show|give me|compare|which|calculate|compute|let me|i['’]d like to know|curious|wondering)\b")
_MINE = lazy(r"(?:조건|가정|기본\s?값|디폴트|전제|입력\s?값|내가 ?(?:말|준|정|넣|입력)|제가 ?(?:말|준|정|넣|입력)|임의로|네가 ?(?:정|넣)|마음대로|안 ?말한|말하지 ?않은)|\b(?:assum(?:e|ed|ing|ptions?)|defaults?|conditions?|inputs?|mine|premises?|parameters?|settings)\b|\bvalues?\b.{0,24}\b(?:i (?:gave|said|set)|you (?:use|used|pick|picked|chose))\b|\b(?:numbers?|figures?)\b.{0,24}\bmake up\b|\b(?:i (?:gave|said|set|told)|you (?:pick(?:ed)?|chose|made up|filled in))\b.{0,24}\b(?:values?|yourself|you)\b")
_MINE_KO = lazy(r"(?:(?:이|그|중|중에|중에서|어떤|무슨|뭘|뭐|뭐가|무엇|무엇을|무엇이|이거|이건|이게|그거|그건|이번|지금|여기|여기에|혹시|좀|다|전부|모두|각각|따로|서로|둘|둘을|나눠서?|나누어|구분|구분해서?|분리해서?|내가|제가|나는|저는|네가|너가|니가|너는|사용자가|안|않은|않고|한|쓴|쓰인|썼어|썼는지|썼지|썼나요|쓰고|쓴거야|사용한|사용된|사용했어|사용했는지|들어간|들어갔어|깔린|넣은|넣었어|넣었는지|채운|채웠어|말한|말했던|말씀드린|말하지|말한거|준|정한|정했어|잡은|잡았어|입력한|직접|임의로|마음대로|알아서|대신|혼자|그냥|계산|계산한|계산했어|계산했는지|계산된|결과|나온|나왔어|이렇게|그렇게|현재|적용된|적용한|적용했어|기준|전제|목록|리스트|정리|표로|표)"
                 r"(?:은|는|이|가|을|를|에|에는|의|도|만|로|으로|과|와|랑|이랑|하고|해|해서|야|거야)?|(?:조건|가정|기본값|기본|디폴트|값|값들|입력값|전제|항목|숫자|수치|거|것|건|걸|게)(?:들)?(?:은|는|이|가|을|를|에|의|도|만|로|으로|과|와|랑|이랑|하고|이야|야|이에요|예요|인지|인가요?|이고|인|으로는|한|된|했어요?|했는지|했지|하고|해서|한거야|한거|있어요?)?|(?:거|것|건)(?:야|예요|죠|지|니|인가요?|입니까|에요)|(?:뭐|무엇|뭔|어떻)[가-힣]{0,4}|(?:알려|보여|말해|구분해|구분|나눠|나누어|정리해|설명해|적어|써|해)\s?(?:줘요?|주세요|줄래요?|봐|주라|줄 ?수)?|(?:줘요?|주세요|줄래요?|줄|수|있어요?|있나요?|있는지|있니|있습니까|있었어|있|없어|궁금해요?|어떤지|뭔지|무엇인지|맞아|했어요?|했니|했나요|했는지|했지|한|하고|된|되어))")
_MINE_EN = frozenset("what which whats what's how did do does you i me my mine your yours are is was were the a an of and or any there assume assumed assuming assumption assumptions default defaults condition conditions value values input inputs parameter parameters number numbers figure figures setting settings premise premises ones one use used using set gave give given say said said told came come from into in for this that it these those here show tell list me separate split apart between difference distinguish from versus vs vs. made make make up pick picked choose chose chosen by yourself on own not didn't filled fill work worked out calculation calculate calculated based with to go went result results have had put please can could everything all each just only myself behind".split())
_KEY = lazy(r"(?:영향|중요|좌우|민감|결정적|크게 ?(?:바꾸|바뀌|움직|작용)|핵심)|\b(?:affects?|matters?|impacts?|influences?|drives?|moves?|important|sensitive|key|biggest|effect|sways?)\b")
_KEY_MOST = lazy(r"제일|가장|최고|크게|큰|뭐|무엇|어떤|어느|핵심|\bmost\b|\bbiggest\b|\blargest\b|\bstrongest\b|\bgreatest\b|\bkey\b|\bmain(?:ly)?\b")
_KEY_KO = lazy(r"(?:뭐|뭔|무엇|어떤|어느|무슨|제일|가장|결과|조건|값|요인|요소|항목|변수|숫자|입력값|것|거|게|건|크게|큰|큰지|커|크|많이|많은|영향|중요|중요도|민감|결정|핵심|좌우|이|그|여기|여기서|중|중에|중에서|계산|최고|작용|바꾸|바뀌|움직|주|줘|미치|미쳐|끼치|끼쳐|받|알려|보여|말해|궁금|순|순서|하|해|한|할|야|인|일|지|지금|현재)(?:[가-힣]{0,6})")
_KEY_EN = frozenset("what which whats what's is are the a an of in on here has have does do condition conditions input inputs value values factor factors thing things number numbers variable variables affects affect affecting matters matter impact impacts influence influences drives drive moves move important sensitive key biggest largest strongest greatest effect sways most main mainly result results outcome it this to for me tell show us one ones i you should change changes changing first calculation work far by".split())
_SET_BY = lazy(rf"^[\s\W]*(?:혹시\s)?(?:그\s|이\s)?(?P<l>{NAME})(?:의|{_J})?\s?(?:값(?:은|을|이)?\s?)?(?:은\s|는\s)?(?:누가|누구(?:가|야|지)?)\s?(?:(?:정|말|결정|입력|설정|지정)(?:했|한|하신|해 ?준)|정해진|넣(?:었|은)|준|줬|바꿨|바꾼)?[가-힣\s]{{0,12}}[\s.?？!]*$|^\W*(?:누가)\s{_THE}(?P<l3>{NAME}){_J}\s?(?:값(?:을)?\s?)?(?:정|말|결정|입력|설정|넣|바꿨)[가-힣\s]{{0,8}}[\s.?？!]*$"
                  rf"|^\W*(?:and |so |hey |ok )*who(?:['’]s| has| had| was it that| is it that)? (?:set|chose|decided|decided on|picked|gave|said|put in|entered|came up with|provided|changed|determined|specified|told you) {_THE}(?P<l2>{NAME})(?: (?:value|number|to be that|like that|that way))?[\s.?!]*$|^\W*whose (?:number |value |idea )?(?:is|was) {_THE}(?P<l4>{NAME})[\s.?!]*$")
_WHAT_KO = lazy(rf"^[\s\W]*(?:그럼\s|그러면\s|아까\s|방금\s|혹시\s|지금\s|현재\s|그래서\s|참\s)*{_WORK}(?P<p>{NAME})(?:값|의 값)?{_J}\s?(?:값(?:은|이|을)?\s)?(?:지금\s|현재\s|아까\s|결국\s|그래서\s|다시\s|총\s|좀\s|정확히\s)*"
                r"(?:궁금(?:해요?|합니다|한데요?|하네요?)|(?:얼마|뭐|몇(?:\s?[가-힣%])?|어떻게)(?:로|라고|이라고)?\s?(?:나왔|나온|됐|되었|계산됐|였|이었|했)[가-힣]{0,5}(?:\s?(?:거|것)[가-힣]{0,3})?(?:\s?(?:궁금해요?|기억이 ?안 ?나(?:요|네요?)?))?|(?:얼마|뭐)였[가-힣]{0,3}|(?:얼마|뭐|몇(?:\s?[가-힣%])?|어떻게)?(?:로|라고)?\s?(?:나왔|나온|됐|되|이|였|인)?[가-힣]{0,2}지?\s?(?:다시|한 ?번 ?더|또)\s?(?:한 ?번\s?)?(?:알려|말해|보여|얘기해|불러)\s?(?:줘요?|주세요|줄래요?|줄 ?수 ?있어요?)|까먹었[가-힣]{0,3}|기억이 ?안 ?나[가-힣]{0,3}|알고 ?싶[가-힣]{0,3})[\s.?？!~]*$")
_WHAT_EN = lazy(rf"^\W*(?:(?:and|so|ok|okay|hey|hi|then|again|now|please|sorry)[\s,]+)*(?:(?:can|could|would|will) you )?(?:please )?(?:"
                rf"(?:what|how much)(?: did| does| has| was| is|['’]s) {_THE}(?P<p>{NAME})(?: value| figure)? (?:come (?:to|out (?:to|at|as)|up to)|end up(?: being| as| at)?|turn out(?: to be)?|work out (?:to|at|as)|total|amount to|get to|now|again)"
                rf"|(?:remind me (?:of|about|what) |(?:i|we)(?:['’]d| would) (?:like|love) to (?:know|see|hear) |i (?:want|need) to (?:know|see) |i forgot |i forget |i['’]?m (?:curious|wondering) (?:about|what) |i can['’]?t remember |tell me (?:about )?|(?:do you )?(?:remember|know) |let me (?:know|see) |give me |repeat )(?:what )?(?:again )?{_THE}(?P<p2>{NAME})(?: (?:is|was|came to|comes to|came out (?:to|at|as)|ended up(?: being)?|turned out to be))?)(?: (?:again|now|once more|please|in the end|exactly|then|at the moment))*[\s.?!]*$")


# "수량은 내가 말한 거야?", "did I give you the quantity?": where one value came from
_MY_OWN = lazy(rf"^\W*(?P<l>{NAME}){_J}\s?(?:값(?:은|이)?\s)?(?:혹시\s)?(?:(?:내가|제가|네가|너가|니가)\s(?:직접\s|임의로\s|마음대로\s)?(?:말한|말했던|말씀드린|준|정한|넣은|입력한|고른)\s?(?:거|것|값)|기본\s?값|디폴트)(?:이|인)?(?:야|예요|에요|이에요|가요|거야|지|죠|니|입니까|인가요?|맞아요?|맞나요?)?[\s.?？!]*$"
               rf"|^\W*(?:did i (?:give(?: you)?|set|say|tell you|choose|mention) {_THE}(?P<l2>{NAME})|(?:is|was) {_THE}(?P<l3>{NAME}) (?:a default|the default|my (?:number|value)|something i (?:said|gave|set)|assumed|made up))[\s.?!]*$")
# "수량 30으로 바꿀 필요 없어", "수량이 30으로 잘못 들어갔어": a value is said, and none is to be stored
_NO_NEED = lazy(rf"^\W*(?:굳이\s|꼭\s)?{L}{_J}\s?(?:굳이\s|꼭\s)?{V}{_TO}\s?(?:바꿀|변경할|수정할|고칠|할|올릴|내릴|늘릴|줄일|맞출)\s?(?:필요|이유|까닭)(?:는|은|가|이|도|까지|까지는)?\s?(?P<no>있|없)[가-힣\s]{{0,6}}[\s.?？!~]*$"
                rf"|^\W*(?:(?P<en>do (?:i|we) (?:really )?(?:need|have) to|is there any need to)|(?:there['’]?s|there is) no need to|(?:i|we|you) (?:do not|don['’]?t) (?:need|have) to|no need to) {_PUT} {_THE}(?P<l2>{NAME}) (?:to |at )?(?P<v2>{NUM})[\s.?!]*$")
_GONE_WRONG = lazy(rf"^\W*{L}{_J}\s?{V}(?:{_TO}|이라고|라고)?\s?잘못\s?(?:들어갔|들어가|입력|적혔|적혀|돼|되|나왔|나와|계산|잡혔|잡혀)[가-힣\s]{{0,8}}[\s.!~]*$")


class Frame(NamedTuple):
    """What a message asks about the work there is."""
    kind: str                              # "change", "if", "many", "goal", "along", "mine", "key", "who", "value"
    names: List[Ref] = []                  # the input
    values: Sequence[Number] = ()
    asked: Optional[List[Ref]] = None      # the result it asks for
    was: Optional[Number] = None
    table: bool = False
    jobs: Sequence[Any] = ()               # the works it names


_TABLE = lazy(r"(?<![가-힣])표(?:로|를|에|\s|$)|\btable\b")
_WORKS_ON = lazy(r"[?？]|얼마|알려|보여|어떻게|비교|차이|계산|궁금|말해|몇|뭐|표|은\s*$|는\s*$|구해|정리|각각|만들|뽑아|그려")


def _numeric(refs: Sequence[Ref]) -> bool:
    return any(inquiry._number(getattr(r.job.state.get(r.cid), "value", None)) for r in refs)


def frame(m: Marked) -> Optional[Frame]:
    """The question `m` is, or None. A correction is read by `_change`."""
    t, ko = m.t, bool(re.search("[가-힣]", m.t))
    jobs = [j for js in m.works.values() for j in js]
    if not m.numbers:
        got = _SET_BY.match(t)
        if got:
            return Frame("who", m.names[next(g for g in got.groups() if g)], jobs=jobs)
        got = (_WHAT_KO if ko else _WHAT_EN).match(t)
        if got:
            return Frame("value", asked=m.names[got.group("p") if ko else got.group("p") or got.group("p2")], jobs=jobs)
        got = _MY_OWN.match(t)
        if got:
            return Frame("who", m.names[next(g for g in got.groups() if g)], jobs=jobs)
    if len(m.numbers) == 1:
        got = _NO_NEED.match(t)
        if got:
            asks = got.group("no") == "있" or got.group("en")
            return Frame("if" if asks else "leave", m.names[got.group("l") or got.group("l2")], list(m.numbers.values()), jobs=jobs)
        got = _GONE_WRONG.match(t)
        if got:
            return Frame("wrong", m.names[got.group("l")], list(m.numbers.values()), jobs=jobs)
    words = re.findall(r"[가-힣]+|[a-z]+(?:['’][a-z]+)?", re.sub(rf"{JOB}(?:에서|에|의|은|는|이|가|을|를)?", " ", re.sub(rf"{NAME}(?:에서|에|의|은|는|이|가|을|를)?", " ", t)))
    of = lambda pat, some: all(pat.fullmatch(w) if re.search("[가-힣]", w) else w.replace("’", "'") in some for w in words)  # noqa: E731
    if not m.numbers and words:
        if not m.names and _MINE.search(re.sub(JOB, " ", t)) and (_WORKS_ON.search(t) or _ASKS_EN.search(t) or re.search(r"있|나눠|구분|줘|\blist\b|\bseparate\b", t)) and of(_MINE_KO, _MINE_EN):
            return Frame("mine", jobs=jobs)
        if _KEY.search(t) and _KEY_MOST.search(t) and len(m.names) < 2 and all(not r.given for rs in m.names.values() for r in rs) and of(_KEY_KO, _KEY_EN):
            return Frame("key", asked=next(iter(m.names.values()), None), jobs=jobs)
    given = {c: [r for r in rs if r.given] for c, rs in m.names.items()}
    made = {c: [r for r in rs if not r.given] for c, rs in m.names.items()}
    if not m.names or len(m.numbers) > several.MAX_VALUES:
        return None

    def rest(*used: str) -> Optional[Tuple[bool, Optional[List[Ref]]]]:
        """(True, the result asked for) when what is left beside the condition only asks."""
        left = [c for c in m.names if c not in used]
        if len(left) > 1 or left and not made[left[0]]:
            return None
        return True, made[left[0]] if left else None

    # the value that makes a result: the number belongs to the result
    if len(m.numbers) == 1 and len(m.names) == 2:
        g = (_GOAL_KO if ko else _GOAL_EN).search(t)
        if g:
            p, v = (g.group("p") or g.group("p2"), g.group("v") or g.group("v2")) if ko else (g.group("p"), g.group("v"))
            other = next(c for c in m.names if c != p)
            if made[p] and given[other] and _only_asks(t[:g.start()] + " " + p + " " + t[g.end():]):
                return Frame("goal", given[other], [m.numbers[v]], made[p], jobs=jobs)
    if len(m.numbers) > 1:
        g = (_MANY_KO if ko else _MANY_EN).search(t)
        same = g is not None and all(m.names[c] == m.names[g.group("l")] for c in re.findall(NAME, g.group("all")))
        if g is not None and same and len(re.findall(NUM, g.group("all"))) == len(m.numbers) and given[g.group("l")]:
            got_ = rest(g.group("l"), *re.findall(NAME, g.group("all")))
            around = t[:g.start()] + " ; " + t[g.end():]
            if got_ and _only_asks(around) and (_WORKS_ON if ko else _ASKS_EN).search(around):
                return Frame("many", given[g.group("l")], [m.numbers[c] for c in re.findall(NUM, g.group("all"))], got_[1], table=bool(_TABLE.search(t)), jobs=jobs)
        return None
    if len(m.numbers) == 1:
        g = (_ONE_KO if ko else _ONE_EN).search(t)
        if g is None or not given[g.group("l")]:
            return None
        got_ = rest(g.group("l"))
        around = t[:g.start()] + " ; " + t[g.end():]
        if not got_ or not _only_asks(around) or not (got_[1] or (_WORKS_ON.search(around) if ko else "?" in around)):
            return None
        if not ko and not (_IF_EN.search(t[:g.start()]) and _ASKS_EN.search(t)):
            return None
        if got_[1] is None and ko and not re.search(r"얼마|알려|보여|어떻게|어때|몇|뭐", around):
            return None
        return Frame("if", given[g.group("l")], [m.numbers[g.group("v")]], got_[1], jobs=jobs)
    # no number at all: how a result moves with an input
    ins = [c for c in m.names if given[c] and not made[c]] or [c for c in m.names if given[c]]
    if len(ins) != 1 or len(m.names) > 2:
        return None
    if ko:
        g = _ALONG_KO.search(t)
        if g is None or g.group("l") != ins[0] or not _only_asks(t[:g.start()] + " " + t[g.end():]) or not (_WORKS_ON.search(t[g.end():]) or re.search(r"달라|변하|변해|변화|바뀌|추이|표", t)):
            return None
    elif not _ALONG_EN.search(t) or re.search(r"\bdid\b|\bhas\b", t) or not _only_asks(t) or not _ASKS_EN.search(t):
        return None
    got_ = rest(ins[0])
    return Frame("along", given[ins[0]], (), got_[1], jobs=jobs) if got_ else None


# --- what the names stand for ---------------------------------------------------------------------------------------------------------------
def _readable(job: Any) -> bool:
    return isinstance(job.skill, SpecSkill) and not isinstance(job.skill, lists.ListSkill) and not job.skill.name.startswith("own")


def _one(refs: Sequence[Ref], jobs: Sequence[Any], given: bool) -> Optional[Ref]:
    """The only value `refs` can be, of the works that were named when some were; None when there are two."""
    among = [r for r in refs if r.given == given]
    called = {j.skill.name for j in jobs}
    among = [r for r in among if r.job.skill.name in called] or among
    return among[0] if len({(r.job.skill.name, r.cid) for r in among}) == 1 and _readable(among[0].job) else None


def _pair(f: Frame) -> Optional[Tuple[Ref, Optional[Ref]]]:
    """The input and the result of a question, of one work: each helps to tell which work the other is of."""
    ins = [r for r in f.names if r.given]
    if f.asked is None:
        ref = _one(ins, f.jobs, True)
        return (ref, None) if ref is not None else None
    works = {r.job.skill.name for r in ins} & {r.job.skill.name for r in f.asked}
    ref = _one([r for r in ins if r.job.skill.name in works], f.jobs, True)
    results = [r for r in f.asked if ref is not None and r.job.skill.name == ref.job.skill.name]
    if len(results) > 1:
        labels = {re.sub(r"\s*\([^)]*\)$", "", r.job.skill.label(r.cid)) for r in results}
        primary = [r for r in results if r.job.skill.work.get(r.cid, {}).get("type") == DECISION]
        if len(labels) == 1 and len(primary) == 1:
            results = primary
    out = _one(results, (), False)
    return (ref, out) if ref is not None and out is not None else None


def _value(ref: Ref, n: Number) -> Tuple[Optional[Claim], List[str]]:
    """(the claim that gives the input this number, in the unit the input counts in), or why it cannot take it."""
    skill, state, cid = ref.job.skill, ref.job.state, ref.cid
    item, refused = skill._items[cid], []   # type: Dict[str, Any], List[str]
    if item["parse"] != "number":
        return None, []
    if item.get("unit") == "%" and n.unit in ("원", "won", "krw"):   # money for a percentage is another value
        return None, []
    measure = restated.measured(skill).get(cid)
    if measure is not None:
        amounts = quantity.find(n.said)
        if len(amounts) == 1 and amounts[0].end == len(n.said):
            value = restated.in_unit(item, amounts[0], measure)
            why = skill._outside(cid, value) if value is not None else ("unit", None)
            if why:
                return None, [skill._why(cid, n.said, *why)]
            return Claim(cid, item["type"], value, "probe", label=skill.label(cid)), []
    full = skill.label(cid)
    for lab in dict.fromkeys((full, re.sub(r"\s*\([^)]*\)", "", full))):   # the plain sentence, as it is read everywhere
        plain = f"{lab} {n.said}로 바꿔줘" if skill.lang == "ko" else f"change the {lab} to {n.said}"
        got = skill.interpret(plain, "probe", state, 0)
        if len(got) == 1 and got[0].id == cid and inquiry._number(got[0].value):
            return got[0], []
        if len(got) > 1 and any(c.id == cid for c in got):   # it changes another value with it: the plain reading does both
            return None, []
        refused = refused or (skill.refused(plain, state) if not got else [])
    words = {str(w).lower() for w in (*item.get("units", ()), *item.get("keywords", ()))}
    if n.unit and n.unit not in words and not (n.unit in ("%", "퍼센트", "프로", "percent") and item.get("unit") == "%") and not (n.unit in ("원", "won", "krw") and item.get("currency")):
        return None, refused
    if n.value is None:
        return None, refused
    if skill._outside(cid, n.value):
        return None, refused or [skill._why(cid, n.said, *skill._outside(cid, n.value))]
    if item.get("unit") == "%" and not n.unit and 0 < n.value < 1:
        return None, refused
    old = state.get(cid)
    return Claim(cid, item["type"], n.value, "probe", label=old.label if old is not None and old.label else full), []


# --- the answers ------------------------------------------------------------------------------------------------------------------------------
def _unnamed_change(marked: Marked, jobs: Sequence[Any]) -> Marked:
    """A bare measured correction can address the only input that takes its unit."""
    if marked.names or marked.works or len(marked.numbers) != 1:
        return marked
    number_mark, number = next(iter(marked.numbers.items()))
    if not marked.t.startswith(number_mark):
        return marked
    amounts = quantity.find(number.said)
    if len(amounts) != 1 or not amounts[0].sizes:
        return marked
    refs = [Ref(job, cid, True) for job in jobs if _readable(job)
            for cid, unit in restated.measured(job.skill).items() if quantity.fits(amounts[0], unit)]
    if len(refs) != 1:
        return marked
    name = chr(0xE100)
    trial = marked._replace(t=f"{name} {marked.t}", names={name: refs}, said={**marked.said, name: ""})
    return trial if _change(trial) is not None else marked


def _read(a: "Agent", text: str) -> Optional[Marked]:
    t = str(text)
    if not a.n or len(t) > MAX_CHARS or "\n" in t.strip():
        return None
    jobs = a._jobs()
    marked = mark(t, jobs) if any(_readable(j) for j in jobs) else None
    return _unnamed_change(marked, jobs) if marked is not None else None


def _begins(a: "Agent", text: str) -> bool:
    """Whether a word in `text`, one inside the input's own name included, would begin a work."""
    return bool(settled.owners(a.skills, text))


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """What a message in one of these wordings gets; None for any other message."""
    got = entries.answer(a, text)
    if got is None:
        got = entryask.answer(a, text)
    if got is not None:
        return got
    m = _read(a, text)
    if m is None:
        return None
    change = _change(m)
    if change is not None:
        return _correct(a, text, m, change)
    two = _two(m)
    if two is not None:
        return _pairs(a, text, m, *two)
    against = _against(a, m)
    if against is not None:
        return _tell(a, text, "wrong", *against)
    f = frame(m)
    if f is None or f.kind not in _HOW:
        return None
    say = inquiry._Words(a.lang)
    try:
        got = _HOW[f.kind](a, text, f, say)
    except inquiry._NoAnswer as e:
        got = str(e), "main"
    if got is None:
        return None
    _log.info("read as %s", f.kind)
    return whatif._tell(a, text, got[0], got[1]) if f.kind == "if" else _tell(a, text, f.kind, *got)


Got = Optional[Tuple[str, str]]


def _tell(a: "Agent", text: str, kind: str, said: str, ref: str) -> List["Answer"]:
    from . import notes
    a.n += 1
    a._now.weighed = True    # every word was read here
    try:
        return notes.tell(a, text, a.n, {"many": "compare", "goal": "limit", "along": "table", "mine": "source", "key": "impact", "who": "why", "leave": "check", "wrong": "check"}.get(kind, kind), said, ref)
    finally:
        a._now.weighed = False


def reads(a: "Agent", text: str) -> bool:
    """Whether `answer` would take `text` (see goa.taking)."""
    if entries.reads(a, text) or entryask.read(a, text) is not None:
        return True
    m = _read(a, text)
    if m is None:
        return False
    change = _change(m)
    if change is not None:
        return _target(m, change) is not None
    if _two(m) is not None or _against(a, m) is not None:
        return True
    f = frame(m)
    return f is not None and f.kind in _HOW and (f.kind in ("mine", "key") or f.kind in ("who", "value") and bool(f.names or f.asked) or _pair(f) is not None)


def _target(m: Marked, change: Change) -> Optional[Ref]:
    return _one(change.name, [j for js in m.works.values() for j in js], True)


def _correct(a: "Agent", text: str, m: Marked, change: Change) -> Optional[List["Answer"]]:
    ref = _target(m, change)
    if ref is None:
        return None
    job, now = ref.job, ref.job.state.get(ref.cid)
    known = {str(x).lower() for x in job.skill.names(ref.cid)} - set(specskill.UNITS) if "(" not in job.skill.label(ref.cid) else ()
    if _PLAIN.match(m.t) and not _begins(a, text) and m.said[next(c for c, rs in m.names.items() if rs is change.name)] in known:
        return None
    if now is None or change.was is not None and not (inquiry._number(now.value) and same_value(_as_said(ref, change.was), now.value)):
        return None   # what it was is something else: the readers after this one say so
    claim, refused = _value(ref, change.value)
    if claim is None and not refused:
        return None
    claims = [claim] if claim is not None else []
    if claim is not None:   # "할인 3만원으로": the money off comes, and the percentage goes
        also = job.skill.interpret(text, "probe", job.state, 0)
        if len(also) > 1 and any(c.id == claim.id and same_value(c.value, claim.value) for c in also):
            claims = also
    a.n += 1
    n = a.n
    a._incoming = (f"req.{n}", text)
    a._now.decider = ""
    offers.clear()
    if claim is None:
        from . import notes
        return notes.tell(a, text, n, "check", " ".join([*refused[:1], inquiry._Words(a.lang)("바꾼 것은 없습니다.", "Nothing was changed.")]), job.ref)
    _log.info("req.%d corrects %s to %s, however it was worded", n, claim.id, claim.value)
    return _store(a, text, n, job, claims)


def _two(m: Marked) -> Optional[Tuple[List[Ref], List[Number], str]]:
    """The inputs of one work and the values said for them in two rows (see goa.pairs), and what is asked when it is a what-if."""
    if not m.numbers or len(m.names) < 2 or len(m.numbers) < 2 and not re.search(r"각각|각자|\brespectively\b", m.t):
        return None
    rows, rest = entries.paired(m.t), ""
    if rows is None:
        asked = entries.supposed(m.t, m.t) if re.search(r"면|때|경우|기준|\b(?:if|suppose|with|say|imagine|assume)\b", m.t) else None
        rows = entries.paired(asked.t) if asked is not None and _only_asks(asked.rest) else None
        rest = "if"
    if rows is None:
        return None
    named = [m.names[c] for c in rows.names]
    works = set.intersection(*({r.job.skill.name for r in refs if r.given} for refs in named))
    if len(works) > 1:
        works &= {j.skill.name for js in m.works.values() for j in js} or works
    if len(works) != 1:
        return None
    refs = [_one([r for r in refs if r.job.skill.name in works], (), True) for refs in named]
    if None in refs or len({r.cid for r in refs}) != len(refs):   # type: ignore[union-attr]
        return None
    return refs, [m.numbers[c] for c in rows.numbers], rest   # type: ignore[return-value]


def _against(a: "Agent", m: Marked) -> Got:
    """"체중 늘려서 60" of a value that is 70 already: nothing to store, and what is meant is asked."""
    if len(m.names) != 1 or len(m.numbers) != 1 or not entries.TURNS.search(m.t):
        return None
    said = entries.how(m.t)
    ref = _one(next(iter(m.names.values())), [j for js in m.works.values() for j in js], True) if said is not None and said.op == relative.TO and said.way else None
    now = ref.job.state.get(ref.cid) if ref is not None else None
    if ref is None or now is None or not inquiry._number(now.value):
        return None
    claim, _ = _value(ref, next(iter(m.numbers.values())))
    if claim is None or not relative.against(said, now.value, claim.value):
        return None
    return entries.contradicts(said, _called(ref.job.skill, ref.cid), now.value, claim.value, inquiry._Words(a.lang)), ref.job.ref


def _pairs(a: "Agent", text: str, m: Marked, refs: List[Ref], numbers: List[Number], how: str) -> Optional[List["Answer"]]:
    """Each input its own value, all or none of them."""
    from . import notes
    say, job = inquiry._Words(a.lang), refs[0].job
    claims, why = [], ""
    if len(refs) != len(numbers):
        first = f"{_called(job.skill, refs[0].cid)} {numbers[0].said}"
        why = say(f"이름은 {len(refs)}개인데 값은 {len(numbers)}개라 어느 값이 어느 것인지 알 수 없습니다. ‘{first}’처럼 하나씩 알려 주세요.",
                  f"There are {len(refs)} names and {len(numbers)} values, so I can't tell which goes with which. Say them one by one, like “{first}”.")
    else:
        for ref, n in zip(refs, numbers):
            claim, refused = _value(ref, n)
            if claim is None and not refused:
                return None
            if claim is None:
                why = refused[0]
                break
            claims.append(claim)
    if not why and how:
        said = inquiry.suppose(str(text).lower(), job, claims, [], say)
        return whatif._tell(a, text, said, job.ref) if said else None
    a.n += 1
    n = a.n
    a._incoming = (f"req.{n}", text)
    a._now.decider = ""
    offers.clear()
    if why:
        return notes.tell(a, text, n, "check", why + " " + say("바꾼 것은 없습니다.", "Nothing was changed."), job.ref)
    _log.info("req.%d corrects %s, each to the value said for it", n, ", ".join(c.id for c in claims))
    return _store(a, text, n, job, claims)


def _store(a: "Agent", text: str, n: int, job: Any, claims: List[Claim]) -> List["Answer"]:
    was, a._now.all_read = getattr(a._now, "all_read", False), True
    try:
        task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
        if task is not None:
            return a._correct_open(task, claims, text, n, {})
        return a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))
    finally:
        a._now.all_read = was


def _as_said(ref: Ref, n: Number) -> Any:
    got, _ = _value(ref, n)
    return got.value if got is not None else n.value


def _unit(skill: SpecSkill, cid: str) -> str:
    return "%" if skill._items.get(cid, {}).get("unit") == "%" else ""


def _shown(say: Any, skill: SpecSkill, cid: str, v: Any) -> str:
    return say.value(skill, cid, v) + (_unit(skill, cid) if inquiry._number(v) else "")


def _called(skill: SpecSkill, cid: str) -> str:
    """The name of a value without the unit in brackets behind it."""
    return re.sub(r"\s*\([^)]*\)$", "", skill.label(cid)) or skill.label(cid)


def _kept(say: Any) -> str:
    return say("저장된 값은 그대로입니다.", "Nothing stored was changed.")


def _result(skill: SpecSkill, base: State, cid: str) -> str:
    """The result to tell when none was named: the last decision that is a number, of those the input `cid` moves."""
    ends = [c for c in skill.produces if base.get(c) is not None and inquiry._number(base.get(c).value)]
    moved = set(base.dependents([cid]))
    ends = [c for c in ends if c in moved] or ends
    return ([c for c in ends if base.get(c).type == DECISION] or ends or [""])[-1]


def _if(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    pair = _pair(f)
    if pair is None:
        return None
    ref, out = pair
    claim, refused = _value(ref, f.values[0])
    job, skill = ref.job, ref.job.skill
    if claim is None:
        return (" ".join([*refused[:1], _kept(say)]), job.ref) if refused else None
    base = inquiry.done(job)
    if out is None or base.get(out.cid) is None or not inquiry._number(base.get(out.cid).value):
        said = inquiry.suppose(str(text).lower(), job, [claim], [], say)
        return (said, job.ref) if said else None
    name, was = _called(skill, out.cid), base.get(out.cid).value
    label, old = _called(skill, claim.id), base.get(claim.id)
    if base.restated(claim):
        return say(f"{i18n.josa(name, '은/는')} {say.value(skill, out.cid, was)}입니다. 지금 {i18n.josa(label, '이/가')} 이미 {_shown(say, skill, claim.id, claim.value)}입니다.",
                   f"The {name} is {say.value(skill, out.cid, was)}: the {label} is {_shown(say, skill, claim.id, claim.value)} already."), job.ref
    trial = inquiry._suppose(skill, base, [claim])
    offers.put(skill.name, job.ref, [(claim.id, claim.value)])
    now = trial.get(out.cid)
    if now is None or now.status != CONFIRMED or not inquiry._number(now.value):
        return " ".join([say(f"그 값으로는 {i18n.josa(name, '을/를')} 계산할 수 없습니다.", f"There is no {name} with that value."), *skill.waiting(trial), _kept(say)]), job.ref
    then, had = say.value(skill, out.cid, now.value), _shown(say, skill, claim.id, old.value) if old is not None and old.value is not None else say("없음", "none")
    new = _shown(say, skill, claim.id, claim.value)
    before = say.value(skill, out.cid, was)
    if then == before and not same_value(now.value, was):   # rounded alike: every digit tells them apart
        then, before = say.exact(skill, out.cid, now.value), say.exact(skill, out.cid, was)
    lead = say(f"{i18n.josa(name, '은/는')} {then}입니다.", f"The {name} would be {then}.")
    what = say(f"{label} {had} → {i18n.josa(new, '으로/로')} 가정한 값이고, ", f"That supposes {label} {had} → {new}; ") + (
        say("지금과 같습니다.", "it is the same now.") if same_value(now.value, was) else say(f"지금은 {before}입니다.", f"it is {before} now."))
    more = inquiry._difference(str(text).lower(), skill, base, {out.cid: was}, {out.cid: now.value}, [out.cid], say) if not same_value(now.value, was) else []
    return " ".join([lead, what, *more, _kept(say), *([say.unfinished(job)] if say.unfinished(job) else [])]), job.ref


def _rows(job: Any, cid: str, out: str, values: Sequence[Any]) -> List[Tuple[Any, Any]]:
    """(value of the input, the result with it); None for a value there is no result with."""
    got = []
    for v, trial in several.trials(job.skill, inquiry.done(job), cid, values):
        c = trial.get(out)
        got.append((v, c.value if c is not None and c.status == CONFIRMED and inquiry._number(c.value) else None))
    return got


def _many(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    pair = _pair(f)
    if pair is None or pair[1] is None and not f.table:   # no result named: every one that differs is told by goa.confirm
        return None
    ref, asked = pair
    job, skill, base = ref.job, ref.job.skill, inquiry.done(ref.job)
    out = asked.cid if asked is not None else _result(skill, base, ref.cid)
    claims = [_value(ref, n) for n in f.values]
    if not out or not inquiry._number(getattr(base.get(out), "value", None)):
        return None
    why = [r[0] for c, r in claims if c is None and r][:2]
    if any(c is None and not r for c, r in claims):
        return None
    if why and len(why) == len(claims):
        return " ".join([*why, _kept(say)]), job.ref
    values = list(dict.fromkeys(c.value for c, _ in claims if c is not None))
    for v in values[:offers.MAX_SETS]:
        offers.put(skill.name, job.ref, [(ref.cid, v)])
    told = _listed(job, ref.cid, out, _rows(job, ref.cid, out, values), f.table, say)
    return "\n".join([told, *why]), job.ref


def _listed(job: Any, cid: str, out: str, rows: Sequence[Tuple[Any, Any]], table: bool, say: Any) -> str:
    skill, state = job.skill, inquiry.done(job)
    label, name, now = _called(skill, cid), _called(skill, out), getattr(state.get(cid), "value", None)
    shown = lambda r: say.exact(skill, out, r) if r is not None else say("계산할 수 없음", "no value")  # noqa: E731
    found = [r for _, r in rows if r is not None]
    if len(found) > 1 and all(same_value(r, found[0]) for r in found):
        lead = say(f"{label}에 따라 {i18n.josa(name, '은/는')} 달라지지 않습니다. 모두 {shown(found[0])}입니다.", f"The {name} does not change with the {label}: it is {shown(found[0])} for all of these.")
    elif len(rows) == 2 and len(found) == 2:
        gap = specskill._tidy(abs(rows[1][1] - rows[0][1]))
        lead = say(f"{name} 차이는 {say.exact(skill, out, gap)}입니다.", f"The {name} differs by {say.exact(skill, out, gap)}.")
    else:
        lead = say(f"{label}에 따른 {name}입니다.", f"The {name} for each {label}:")
    if table:
        body = tables._grid([label, name], [[_shown(say, skill, cid, v), shown(r)] for v, r in rows], (True, True))
    else:
        body = "\n".join(f"- {label} {_shown(say, skill, cid, v)}{say('(지금)', ' (now)') if now is not None and same_value(v, now) else ''}: {shown(r)}" for v, r in rows)
    return "\n".join([lead, body, " ".join(filter(None, [_kept(say), say.unfinished(job)]))])


def _goal(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    pair = _pair(f)
    if pair is None or pair[1] is None:
        return None
    ref, out = pair
    base = inquiry.done(ref.job)
    if base.get(ref.cid) is None or not inquiry._number(getattr(base.get(out.cid), "value", None)):
        return None
    try:
        return inquiry._exactly(ref.job.skill, base, ref.cid, out.cid, f.values[0].value, say), ref.job.ref
    except seek.TooMany:
        return None


def around(skill: SpecSkill, base: State, cid: str) -> List[Any]:
    """Five values of an input about the one it has, in round steps, within what it can take."""
    item, now = skill._items[cid], base.get(cid).value
    whole = float(now).is_integer() and cid not in skill._percents
    size = abs(now) * 0.1 or 1
    unit = 10.0 ** (len(str(int(size))) - 1) if size >= 1 else 0.1 if size >= 0.1 else 0.01
    step = max((k * unit for k in (1, 2, 5) if k * unit <= size * 1.0001), default=unit)
    step = max(1.0, step) if whole or step >= 1 else step
    low, high = item.get("min", 0), item.get("max", specskill._MAX_NUMBER)
    fits = [v for k in range(-6, 7) for v in [specskill._tidy(round(now + k * step, 4))] if low <= v <= high and (v or not now)]
    at = min(range(len(fits)), key=lambda i: abs(fits[i] - now))
    first = max(0, min(at - 2, len(fits) - 5))
    return fits[first:first + 5]


def _along(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    pair = _pair(f)
    if pair is None:
        return None
    ref, asked = pair
    job, skill, base = ref.job, ref.job.skill, inquiry.done(ref.job)
    out, now = asked.cid if asked is not None else _result(skill, base, ref.cid), base.get(ref.cid)
    if not out or now is None or not inquiry._number(now.value) or not inquiry._number(getattr(base.get(out), "value", None)):
        return None
    rows = [r for r in _rows(job, ref.cid, out, around(skill, base, ref.cid)) if r[1] is not None]
    if out in base.dependents([ref.cid]) and rows and all(same_value(r, rows[0][1]) for _, r in rows):   # it moves in larger steps
        wide = [specskill._tidy(now.value * k) for k in (0.5, 1, 1.5, 2, 3)]
        wide = [int(v) if isinstance(now.value, int) else v for v in wide if not skill._outside(ref.cid, v)]
        more = [r for r in _rows(job, ref.cid, out, list(dict.fromkeys(wide))) if r[1] is not None]
        rows = more if len(more) >= 3 else rows
    return (_listed(job, ref.cid, out, rows, False, say), job.ref) if len(rows) > 1 else None


def _works(a: "Agent", f: Frame) -> List[Any]:
    jobs = [j for j in a._jobs() if _readable(j)]
    called = {j.skill.name for j in f.jobs}
    return [j for j in jobs if j.skill.name in called] or ([] if called else jobs)


def _mine(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    """Which values the user said, in which request, and which are defaults. Both come from the claims, never from a guess."""
    jobs = _works(a, f)[:inquiry.MAX_JOBS]
    out = []
    for job in jobs:
        skill, state = job.skill, inquiry.done(job)
        said, usual, fed = [], [], []   # type: List[str], List[str], List[str]
        for i in skill.inputs:
            c = state.get(i["id"])
            if c is None or c.value is None or c.status != CONFIRMED:
                continue
            row = f"{_called(skill, c.id)} {say.exact(skill, c.id, c.value) if inquiry._number(c.value) else say.value(skill, c.id, c.value)}{_unit(skill, c.id) if inquiry._number(c.value) else ''}"
            if state.get(link_id(c.id)) is not None or links.computed(state, c):
                fed.append(row)
            elif c.source_ref == specskill.DEFAULT:
                usual.append(row)
            else:
                nth = say.nth(c.from_)
                said.append(row + (f"({nth})" if say.ko else f" ({nth})") if nth else row)
        lines = [say("말씀하신 조건: ", "You said: ") + ", ".join(said) + "." if said else say("직접 말씀하신 조건은 없습니다.", "You set none of the values yourself."),
                 say("기본값: ", "Defaults: ") + ", ".join(usual) + "." if usual else say("기본값으로 넣은 조건은 없습니다.", "No default was used.")]
        if fed:
            lines.append(say("다른 값에서 계산한 조건: ", "Worked out from other values: ") + ", ".join(fed) + ".")
        out.append("\n".join([*([skill.title_on("", state)] if len(jobs) > 1 else []), *lines]))
    return ("\n\n".join(out), jobs[0].ref) if out else None


def _key(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    jobs = _works(a, f)
    if f.asked:
        jobs = [j for j in jobs if any(r.job.skill.name == j.skill.name for r in f.asked)]
    rows = [(j, r) for j in jobs[:inquiry.MAX_JOBS] for r in [tables._impact(str(text).lower(), j, say)] if r]
    return ("\n".join(r for _, r in rows), rows[0][0].ref) if rows else None


def _who(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    called = {j.skill.name for j in f.jobs}
    refs = [r for r in f.names if not called or r.job.skill.name in called]
    if len({(r.job.skill.name, r.cid) for r in refs}) != 1 or not _readable(refs[0].job):
        return None
    ref = refs[0]
    label = ref.job.skill.label(ref.cid)
    said = inquiry._why(f"{label} 어디서 나온 값이야?" if say.ko else f"where did the {label} come from?", ref.job, say)
    return (said, ref.job.ref) if said else None


def _held(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    called = {j.skill.name for j in f.jobs}
    refs = [r for r in f.asked or () if not called or r.job.skill.name in called]
    refs = [r for r in refs if not r.given] or refs
    if len({r.job.skill.name for r in refs}) != 1 or not _readable(refs[0].job) or len(refs) > 3:
        return None
    job, skill, state = refs[0].job, refs[0].job.skill, inquiry.done(refs[0].job)
    rows = []
    for cid in dict.fromkeys(r.cid for r in refs):
        c = state.get(cid)
        if c is None or c.status != CONFIRMED or c.value is None:
            return None
        rows.append((_called(skill, cid) if len(refs) == 1 else skill.label(cid), say.exact(skill, cid, c.value) + (_unit(skill, cid) if inquiry._number(c.value) else "")))
    return " ".join(say(f"{i18n.josa(name, '은/는')} {v}입니다.", f"The {name} is {v}.") for name, v in rows), job.ref


def _leave(a: "Agent", text: str, f: Frame, say: Any) -> Got:
    """A value that is not to be stored: what there is stays, and one that is wrong is asked for."""
    pair = _pair(f)
    now = pair[0].job.state.get(pair[0].cid) if pair is not None else None
    if pair is None or now is None or now.value is None:
        return None
    ref, skill = pair[0], pair[0].job.skill
    label, shown = _called(skill, ref.cid), _shown(say, skill, ref.cid, now.value)
    if f.kind == "wrong" and same_value(_as_said(ref, f.values[0]), now.value):
        return say(f"{i18n.josa(label, '은/는')} 지금 {shown}입니다. 맞는 값을 알려 주시면 바꾸겠습니다.", f"The {label} is {shown} now. Tell me the right value and I will change it."), ref.job.ref
    return say(f"{i18n.josa(label, '은/는')} {shown} 그대로입니다. 바꾼 것은 없습니다.", f"The {label} is still {shown}. Nothing was changed."), ref.job.ref


_HOW = {"leave": _leave, "wrong": _leave, "if": _if, "many": _many, "goal": _goal, "along": _along, "mine": _mine, "key": _key, "who": _who, "value": _held}

__all__ = ["Frame", "answer", "around", "frame", "mark", "reads"]
