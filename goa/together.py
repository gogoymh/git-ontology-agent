"""One message that changes something and asks about it, or asks several things.

    수량 30개로 바꾸고 총액이 50만원 넘는지 알려줘     the quantity changes, and 500,000 is no new value
    단가 2만원으로 하고 원가 9000원이면 얼마 남아?     the cost is a number of the question
    세액은 얼마고 합계는 얼마야?                      two questions, each answered

`split` is the only place that parts a message into clauses, and `kind` the only one that says what a clause is: a change, a
question, a fact a question needs ("5명이야"), or a change with a condition on a result. Only the changes reach the readers of
values; `goa.asked` answers the questions from the state the changes lead to. This holds with and without a model."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, NamedTuple, Optional, Tuple

from . import earlier, i18n, inquiry, log, notes, orders, settled, speech, worded
from .intake import Message, whole
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("together")
asked, edits = map(later, ("asked", "edits"))

MAX_CHARS, MAX_PARTS = 400, 8
CHANGE, ASK, TOLD, WHEN, BARE = "change", "ask", "told", "when", "bare"    # bare: values, and nothing said to do with them


class Part(NamedTuple):
    kind: str
    text: str


# Where one clause ends and another begins. The verb before "고" gets the ending of an order of its own (goa.orders).
_VERBS = {**dict(orders._ENDS), "팔": "팔았어", "나갔": "나갔어", "들어왔": "들어왔어", "썼": "썼어", "끝냈": "끝냈어", "했": "했어", "보냈": "보냈어", "샀": "샀어", "마쳤": "마쳤어", "받았": "받았어", "돌려놓": "되돌려줘", "돌리": "되돌려줘", "되돌리": "되돌려줘",
          "하": "해줘", "이": "이야", "옮기": "옮겨줘", "미루": "미뤄줘", "당기": "당겨줘", "맞추": "맞춰줘", "깎": "깎아줘", "잡": "잡아줘"}
_ASKING_END = r"얼마|몇 ?\S{0,3}?|뭐|언제|어디|많|적|크|작|비싸|싸"
_VERBS.update({"로 하": "로 바꿔줘", "으로 하": "으로 바꿔줘"})
_LEAVES_OUT = ("빼", "제외하", "말")     # "택시 빼고 합계는?" asks about the rest and takes nothing out
_LONG = "|".join(sorted(map(re.escape, (k for k in _VERBS if len(k) > 1)), key=len, reverse=True))
_CUT = lazy(rf"(?P<verb>{_LONG}|(?<=[로게])\s?하|(?:(?<=추가)|(?<=할인)|(?<=적용)|(?<=변경)|(?<=수정)|(?<=삭제)|(?<=제외)|(?<=인상)|(?<=인하)|(?<=완료)|(?<=확정)|(?<=유지)|(?<=취소))하|(?<=[가-힣%\d]\s)(?:빼|넣|팔|썼|했|샀|깎|잡|올리|내리)|(?<=[원개명일%])이)고(?:요|서)?(?:\s*,\s*|\s+)(?:나서\s+)?(?!싶|있|나서)"
            rf"|(?P<ask>{_ASKING_END})(?:이)?고\s*,?\s+"
            r"|(?P<q>[?？])\s*(?=\S)|(?P<stop>[.!。]+)\s+|\n+|\s*;\s*|\s*,(?!\d)\s*(?:and\s+|then\s+|그리고\s+|but\s+)?"
            r"|\s+(?:그리고|그런데|근데)\s+"
            r"|\s+(?:and|then|but)\s+(?:then\s+|also\s+|please\s+)?(?=(?:tell|show|let|check|see|say|split|divide|how|what|whether|is|are|does|do|will|give|which|when|if|the rest of the budget)\b)")
_LEAD = lazy(r"^(?:(?:그리고|그럼|그러면|그다음에?|또|아|참|and|then|also|so|ok(?:ay)?)[\s,]+)+", re.IGNORECASE)

_TELL_KO = r"(?:알려|말해|확인해?|봐|보여|계산해?|체크해?|비교해?|궁금|따져|살펴)"
_ASK = lazy(rf"(?:는지|은지|인지|을지|할지|된지|한지|일지|던지|나요?|까요?|건지|[가-힣]지)(?:도|를|만|은|는)?\s*(?:좀\s*|한 ?번\s*|같이\s*|또\s*|다시\s*)*{_TELL_KO}|(?:얼마|몇|언제|어디|누가|뭐|무엇|며칠|어떻게|어떤|어느)[^,.]*|{_TELL_KO}\s?(?:줘|주세요|줄래|봐)|[?？]\s*$"
            r"|(?:맞지|맞죠|맞아|되나|돼|될까|들어와|들어가|남아|남나|넘어|넘나|넘지)요?\s*[?？.]?\s*$"
            r"|^(?:please |can you |could you )?(?:tell me|let me know|check|see if|see whether|show me|say|split|divide|how|what|whether|which|when|where|who|is|are|does|do|will|did|can|compare)\b", re.IGNORECASE)
_MAKES = lazy(r"(?:넣어|적용해|추가해|해|깎아|빼|할인해|바꿔|올려|내려|만들어)\s?(?:줘|주세요|둬)\s*[.!]*$|^(?:add|set|change|make|raise|lower|increase|reduce|decrease|remove|drop|apply|put|cut|give)\b", re.IGNORECASE)
_DONE = lazy(r"(?:았|었|했|갔|냈|렸|졌|왔|났|샀|팔렸|썼)(?:어|다|음|습니다|어요)|(?:로|으로|만|도|더|까지)\s*(?:해|부탁\S*|바꿔|가자|하자)?\s*[.!]*$|(?:적용|추가|변경|수정|삭제|제거|인상|인하)\s*[.!]*$|\b(?:sold|bought|spent|paid|sent|finished|done|got|used|came|arrived|wrote|went|received)\b", re.IGNORECASE)
_WHEN = lazy(r"(?P<if>.{2,60}?(?:넘|이상이|이하|초과하|미만이|되|안 되)(?:으)?면)\s*(?P<do>.{3,60}(?:줘|주세요|둬|하자|할게))\s*[.!]*$|^if (?P<if_en>.{4,60}?(?:over|exceeds?|above|more than|under|below|less than).{2,30}?),? (?:then )?(?P<do_en>(?:add|apply|give|set|take|put)\b.{3,60})$", re.IGNORECASE)
_PEOPLE = r"(?:우리(?:는|가)?\s*|모두\s*|전부\s*|총\s*|there are |we are |for )?(?:\d{1,4}|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(?:명|사람|인|people|persons?)"
_TOLD = lazy(rf"^\W*{_PEOPLE}(?:이야|야|이에요|예요|입니다|이서|이고|인데)?\W*$"
             r"|^\W*(?:선금|계약금|착수금|보증금|예약금|중도금)(?:으로|은|는|이|을|를)?\s*[₩$]?\d[\d,.]*\s?(?:천만|백만|십만|만|천|억|k|m)?\s?원?(?:을|를|은)?\s*(?:이미 |먼저 |벌써 )?(?:받았|받음|냈|입금|들어왔|있|이야|이고|인데)[가-힣]{0,6}\W*$"
             r"|^\W*(?:예산|budget)(?:은|는|이|가| is|:)?\s*(?:of )?[₩$]?\d[\d,.]*\s?(?:천만|백만|십만|만|천|억|k|m)?\s?(?:원|won)?(?:이야|이고|인데|입니다|이에요)?\W*$"
             r"|^\W*(?:환율|exchange rate)(?:은|는|이|가| is| of|:)?\s*[\d,.]+\s?(?:원|won)?(?:이야|이고|인데|입니다|이에요|기준)?\W*$"
             r"|^\W*(?:1|10|100|1,?000)?\s?(?:엔|달러|유로|위안|파운드|yen|dollars?|euros?|pounds?|yuan)(?:에|당|이|은|는|:| is| =)?\s*(?:약 )?[\d,.]+\s?(?:원|won)(?:이야|이고|인데|입니다|이에요|기준)?\W*$"
             r"|^\W*(?:i|we)(?:['’]ve| have)? (?:already )?(?:got|received|paid|have) (?:a |an )?[₩$]?\d[\d,.]*(?: won)? (?:deposit|advance|down ?payment)\W*$"
             r"|^\W*(?:i|we)(?:['’]ve| have)? (?:already )?(?:got|received|paid) (?:a |an )?(?:deposit|advance|down ?payment) of [₩$]?\d[\d,.]*(?: won)?\W*$", re.IGNORECASE)


_BRACKETS = lazy(r"\([^()]{0,80}\)")


def split(text: str) -> List[str]:
    """The clauses of `text` in the order said, each with an ending of its own."""
    out, at = [], 0
    inside = [(m.start(), m.end()) for m in _BRACKETS.finditer(text)]
    for m in _CUT.finditer(text):
        g = m.groupdict()
        if any(i < m.start() < j for i, j in inside):   # "공수(인월, 20일 기준)는?"
            continue
        verb = g["verb"] or ""
        if verb.strip() in _LEAVES_OUT and _ASK.search((_CUT.split(text[m.end():])[0] or "").lower()):
            continue
        part = text[at:m.start()] + (verb[:len(verb) - len(verb.strip())] + _VERBS[verb.strip()] if verb else f"{g['ask']}야?" if g["ask"] else g["q"] or "")
        part = _LEAD.sub("", part.strip(" ,"))
        if part:
            out.append(part)
        at = m.end()
    rest = _LEAD.sub("", text[at:].strip(" ,"))
    return out + [rest] if rest else out


def kind(clause: str) -> str:
    t = clause.lower()
    if _TOLD.match(t):
        return TOLD
    if _WHEN.match(t) and not re.search(rf"{_TELL_KO}\s?(?:줘|주세요)|[?？]", t):
        return WHEN
    if speech.wavers(t) and len(re.findall(r"\d[\d,.]*", t)) > 1:   # "30개로 할지 40개로 할지 모르겠네" wants both worked out
        return ASK
    if _ASK.search(t) and not (_MAKES.search(t) and not re.search(rf"[?？]|{_TELL_KO}", t)):
        return ASK
    return CHANGE


_CLAIMS = lazy(r"얼마|면|\b(?:what|how|if)\b")


def parts(text: str) -> List[Part]:
    """What each clause of `text` is; a clause that says too little for itself stays with the one before it, and one
    that orders nothing with the question it leads to: "수량이 5개, 15개면 얼마야?"."""
    out: List[Part] = []
    for clause in split(text):
        k, low = kind(clause), clause.lower()
        orders_ = k != CHANGE or bool(_MAKES.search(low) or settled.CHANGE.search(low) or _DONE.search(low) or _BACK.search(low))
        last = out[-1] if out else None
        if last is not None and last.kind == CHANGE and k == ASK and earlier.SUM_UP.search(last.text.lower()):   # "add up the two totals. How much is it?" is one question
            out[-1] = Part(ASK, f"{last.text}, {clause}")
            continue
        if last is not None and last.kind == ASK and last.text[-1:] not in "?？" and re.match(r"\d", low) and not _CLAIMS.search(low):   # "the total for 5, 15 and 25 units?"
            out[-1] = Part(ASK, f"{last.text}, {clause}")
        elif last is not None and last.kind == CHANGE and k == CHANGE and not orders_ and not re.search(r"\d", clause):
            out[-1] = Part(CHANGE, f"{last.text}, {clause}")
        elif last is not None and last.kind == BARE and k in (ASK, WHEN) or last is not None and last.kind == BARE and not orders_:
            out[-1] = Part(k if orders_ else BARE, f"{last.text}, {clause}")
        else:
            out.append(Part(k if orders_ else BARE, clause))
    return out


_BACK = lazy(r"(?:처음|최초|원래|맨 ?앞).{0,16}되돌려줘$|^(?:reset|go back|return)\b.{0,40}\b(?:first|original|start)", re.IGNORECASE)   # "처음 견적으로 돌려놓고 할인만 10%"


def _read(a: "Agent", text: str) -> Optional[List[Part]]:
    """The parts of a message this module takes, or None."""
    if not a.n or len(text) > MAX_CHARS or getattr(a._now, "within", False) or re.match(r"^[^\d,.?!]{1,20}:(?!\d)", text):
        return None
    got = parts(text)
    kinds = [p.kind for p in got]
    if len(got) > MAX_PARTS or BARE in kinds or not (ASK in kinds or WHEN in kinds and CHANGE in kinds or len(got) > 1 and _BACK.search(got[0].text)):
        return None
    return got if worded.read(a, text) is not None else None


def reads(a: "Agent", text: str) -> bool:
    """Whether the message holds a question about the work there is that `goa.asked` answers."""
    got = _read(a, text)
    return got is not None and any(p.kind == ASK and asked.reply(asked.Asked(a, p.text, [x.text for x in got if x.kind == TOLD])) for p in got)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    got = _read(a, text)
    if got is None:
        return None
    told = [p.text for p in got if p.kind == TOLD]
    asks = [p.text for p in got if p.kind == ASK]
    changes = [p.text for p in got if p.kind == CHANGE]
    whens = [p.text for p in got if p.kind == WHEN]
    if changes and (asks or whens) or len(changes) > 1 and _BACK.search(changes[0]):
        return _changed(a, text, changes, whens, asks, told)
    if changes or whens or not asks:
        return None
    return _asked(a, text, asks, told)


def _asked(a: "Agent", text: str, asks: List[str], told: List[str]) -> Optional[List["Answer"]]:
    """Every question of a message that changes nothing. One question GOA has a reader for already goes to that reader."""
    said: List[Tuple[str, Optional["asked.Reply"]]] = []
    last: Optional["asked.Asked"] = None
    for x in asks:
        q = asked.Asked(a, x, told, last, alone=len(asks) == 1)
        said.append((x, asked.reply(q)))
        last = q
    if not any(r for _, r in said) or len(asks) > 1 and all(r is None for _, r in said[1:]) and not told:
        return None
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    if len(asks) == 1:
        return notes.tell(a, text, a.n, "asked", said[0][1].text, said[0][1].ref)   # type: ignore[union-attr]
    out: List["Answer"] = []
    rows, ref = [], "main"
    for x, r in said:
        if r is not None:
            rows.append(r.text)
            ref = r.ref
            continue
        got = asked.elsewhere(a, x)
        rows.append(got or _unknown(a, x))
    return out + notes.tell(a, text, a.n, "asked", "\n".join(rows), ref)


def _unknown(a: "Agent", clause: str) -> str:
    return inquiry._Words(a.lang)(f"‘{clause[:60]}’ 질문에는 답할 값을 찾지 못했습니다.", f"I found no value that answers “{clause[:60]}”.")


def _changed(a: "Agent", text: str, changes: List[str], whens: List[str], asks: List[str], told: List[str]) -> Optional[List["Answer"]]:
    """The changes first, by the readers that take a change alone; then the questions, from the state that leads to."""
    if speech.wavers(text.lower()) or any(speech.judge(c).kind for c in changes):
        return None
    if any(asked.holds(asked.Asked(a, _test(w)[0], [])) is None for w in whens):
        return None   # "수량 50개 이상이면 5% 할인해줘" is a rule on an input, which GOA keeps
    before = asked.standing(a)
    trial = [asked.reply(asked.Asked(a, x, told, None, before)) for x in asks]
    if asks and not any(trial) and not any(asked.elsewhere(a, x) for x in asks):
        return None   # no question about the work: another reader knows what is asked
    was, order = a.n, ", ".join(changes) if len(changes) > 1 and not _BACK.search(changes[0]) and all(_one_work(a, c) for c in changes) else ""
    _log.info("%d changes and %d questions in one message", len(changes) + len(whens), len(asks))
    out: List["Answer"] = []
    for c in [order] if order else changes:
        out += _do(a, c, text)
        if a.pending:
            return out
        a._relink()
    for w in whens:
        out += _judged(a, w, text)
    if a.n == was:
        a.n += 1
    last = None
    rows, ref = [], "main"
    for x in asks:
        q = asked.Asked(a, x, told, last, before)
        r, last = asked.reply(q), q
        if r is not None:
            ref = r.ref
        rows.append(r.text if r is not None else asked.elsewhere(a, x) or _unknown(a, x))
    if rows:
        out += notes.tell(a, " ".join(asks), a.n, "asked", "\n".join(rows), ref)
    return out


def _one_work(a: "Agent", clause: str) -> bool:
    return edits.reader(a, clause) is not None


def _do(a: "Agent", clause: str, text: str) -> List["Answer"]:
    a._now.within = True
    try:
        return a._read(Message(clause, whole(text), getattr(text, "redacted", False)))
    finally:
        a._now.within = False


def _test(clause: str) -> Tuple[str, str]:
    """The condition of "총액이 40만원 넘으면 할인 10% 넣어줘", as a question, and what is to be done."""
    m = _WHEN.match(clause.lower())
    g = m.groupdict() if m else {}
    return re.sub(r"(?:으)?면$", "어?", g.get("if") or g.get("if_en") or ""), g.get("do") or g.get("do_en") or ""


def _judged(a: "Agent", clause: str, text: str) -> List["Answer"]:
    """"총액이 40만원 넘으면 할인 10% 넣어줘" beside a change: judged once, with the new total, and said so."""
    say, (test, do) = inquiry._Words(a.lang), _test(clause)
    got = asked.holds(asked.Asked(a, test, []))
    a_n = a.n
    if got is None:
        return notes.tell(a, clause, a_n, "asked", _unknown(a, clause))
    yes, how = got
    if not yes:
        return notes.tell(a, clause, a_n, "asked", say(f"{how} 그래서 ‘{do}’ 부분은 반영하지 않았습니다. 지금 값으로 한 번만 판단한 것입니다.", f"{how} So I did not {do}. I judged it once, with the values there are now."))
    a._notices.append(say(f"{how} 그래서 말씀대로 반영했습니다. 지금 값으로 한 번만 판단했고, 나중에 합계가 바뀌어도 다시 판단하지 않습니다.", f"{how} So I did it. I judged this once and will not judge it again when the total changes."))
    return _do(a, do, text)


__all__ = ["Part", "answer", "kind", "parts", "reads", "split"]
