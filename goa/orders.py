"""Several orders in one message, before anything reads a value out of it.

`called_off` takes out what the speaker took back in the same breath ("30개로 바꿔줘. 아니다 그냥 놔둬"): only the order right
before the take-back words, or the one whose name they say. `spread` gives one change to every value it names ("수량이랑
단가 둘 다 두 배로"). `cut` parts orders joined by "하고" or "and", each ending as an order of its own, and `shown` parts a
request to see the result from the change it follows."""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple, Tuple

from . import log, negation, settled, speech
from .patterns import lazy

_log = log.get("orders")

_DROP = (r"(?:놔 ?둬|그냥 ?(?:둬|두자|둘게)|놔두자|놔둘래|그대로 ?(?:둬|두자|놔둬|둘게|둘래|할게|가자|하자|둡시다)|내버려 ?둬|취소(?:해 ?줘|해 ?주세요|할게|하자|할래|해)?|됐어|관둬|관두자|그만두자|그만둘래"
         r"|없던 ?(?:걸|일|거|것)로(?: ?(?:해 ?줘|하자|할게|해))?|안 ?(?:바꿀래|할래|바꿀게|할게|해도 ?돼)|하지 ?말자)(?:요)?")
_OOPS = r"(?:아니다|아니야|아냐|아니지|아니|됐어|됐다|됐고|잠깐만?|잠시만|생각해 ?보니|다시 ?생각하니)"
_BACK = lazy(rf"(?:^|(?<=[\s,.!~;…?？]))(?:(?:아|어|앗|음|근데|그런데)[\s,.]+)*(?:(?P<oops>{_OOPS})[\s,.!…]*)?(?:(?:방금|그|이)\s?(?:거|건|것은?|말은?)\s*)?(?:(?P<name>[^\s,.!?\d]{{1,12}}(?: [^\s,.!?\d]{{1,12}})?)(?:은|는)\s+)?"
             rf"(?:그냥\s*|일단\s*|다시\s*)?{_DROP}[\s.!~]*$")
_BACK_EN = lazy(r"(?:^|(?<=[\s,.!;…-]))(?P<oops>(?:(?:oh|hmm|wait|actually|no|nah|nope|sorry|ok|okay|on second thought)[\s,.]+)*)(?P<drop>never ?mind(?: that| it)?|forget (?:it|that|about it)|leave (?:it|that|them)(?: as (?:it |they |that )?(?:is|are)| alone| be)?"
                r"|cancel (?:that|it)|scratch that|don['’]?t(?: do (?:it|that))?|keep (?:it|them|that)(?: as (?:it |they )?(?:is|are)| the same)?|skip (?:it|that))[\s.!]*$")
_SENTENCE = lazy(r"[.!?。\n;]+\s+|\n+")


def called_off(text: str) -> Tuple[str, bool]:
    """(`text` without the order it takes back, whether it took one back). The words stay "" when nothing is left."""
    t = text.lower()
    if len(t) > 600:
        return text, False
    m = _BACK.search(t) or _BACK_EN.search(t)
    before = text[:m.start()].rstrip(" ,.!~;…-") if m else ""
    if not m or not before or not (negation._ACTS.search(before.lower()) or re.search(r"\d[^?？]{0,12}[?？]\s*$", t[:m.start()])) or negation._forbids(before.lower()) and "oops" not in m.groupdict():
        return text, False
    g = m.groupdict()
    ended = bool(re.search(r"[.!?。\n;…~]\s*$", t[:m.start()]))
    if "drop" in g:
        plain = g["drop"].startswith(("leave", "keep", "cancel", "don", "skip"))   # these are orders of their own without a "no"
        if re.search(r"\b(?:and|but|or|to|then)\s*$", t[:m.start()]) or plain and not g["oops"] and not ended or re.search(r"\b(?:don['’]?t|do not|never)\b", before.lower()):
            return text, False
    elif not g["oops"] and (not ended or g.get("name")):
        return text, False
    parts, at = [], 0
    for x in [*_SENTENCE.finditer(before), None]:
        end = x.end() if x else len(before)
        if before[at:end].strip():
            parts.append(before[at:end])
        at = end
    name = (g.get("name") or "").strip()
    if name and not re.fullmatch(r"그거|이거|그건|이건|그것|나|저|우리", name):
        orders = cut(before)
        kept = [o for o in orders if name not in o.lower()]
        if len(kept) == len(orders):
            return text, False   # it keeps something the orders before it do not touch
        _log.info("one of %d orders is taken back", len(orders))
        return ", ".join(kept), True
    _log.info("the order before %r is taken back", m.group().strip())
    return "".join(parts[:-1]).strip(), True


# --- one change for several values ------------------------------------------------------------------------------------------------
def spread(text: str, names: Iterable[str]) -> str:
    """"수량이랑 단가 둘 다 두 배로 해줘" as "수량 두 배로 해줘, 단가 두 배로 해줘", for names of values there are."""
    known = sorted({n.lower() for n in names if len(n) > 1}, key=len, reverse=True)[:400]
    t = text.lower()
    if not known or len(t) > 300 or speech.asks(t) and not speech.ORDER.search(t) or speech.supposes(t) or not settled.CHANGE.search(t):
        return text
    one = "(?:" + "|".join(map(re.escape, known)) + ")"
    ko = re.search(rf"(?P<a>{one}(?:\s?,\s?{one})*)\s?(?:이랑|랑|하고|과|와|,)\s*(?P<b>{one})(?:은|는|을|를|도)?\s*(?:둘 ?다|모두|전부|다|각각|같이|똑같이)?\s*(?P<do>(?:[^,.;가-힣]|[가-힣](?!고\s)){{2,40}}?(?:줘|주세요|해|자|요))(?P<rest>[\s.!~]*)$", t)
    if ko and re.search(r"\d|배|절반", ko.group("do")) and not re.search(one, ko.group("do")) and not re.search(r"서로|합", ko.group("do")):
        said = [x.strip() for x in ko.group("a").split(",")] + [ko.group("b")]
        out = text[:ko.start()] + ", ".join(f"{x} {ko.group('do').strip()}" for x in said)
        _log.info("one change is given to %d values", len(said))
        return out
    en = re.search(rf"\b(?P<verb>double|triple|halve|raise|increase|lower|reduce|decrease|cut|bump|drop)\s+(?:both\s+|up\s+)?(?:the\s+|my\s+)?(?P<a>{one})\s*(?:,|and|&)\s*(?:the\s+)?(?P<b>{one})(?P<by>\s+(?:both\s+)?by\s+[^,.;]{{1,20}}|\s+in half)?(?P<rest>[\s.!]*)$", t)
    if en and (en.group("by") or en.group("verb") in ("double", "triple", "halve")):
        by = re.sub(r"\bboth\s+", "", en.group("by") or "")
        _log.info("one change is given to 2 values")
        return f"{text[:en.start()]}{en.group('verb')} the {en.group('a')}{by}, {en.group('verb')} the {en.group('b')}{by}"
    return text


# --- orders joined together -------------------------------------------------------------------------------------------------------
_ENDS = (("바꿔주", "바꿔줘"), ("바꾸", "바꿔줘"), ("추가해주", "추가해줘"), ("추가하", "추가해줘"), ("제외하", "제외해줘"), ("삭제하", "삭제해줘"), ("변경하", "변경해줘"), ("수정하", "수정해줘"), ("빼주", "빼줘"), ("빼", "빼줘"),
         ("넣어주", "넣어줘"), ("넣", "넣어줘"), ("지우", "지워줘"), ("없애", "없애줘"), ("올려주", "올려줘"), ("올리", "올려줘"), ("내려주", "내려줘"), ("내리", "내려줘"), ("늘려주", "늘려줘"), ("늘리", "늘려줘"), ("줄여주", "줄여줘"),
         ("줄이", "줄여줘"), ("낮추", "낮춰줘"), ("높이", "높여줘"), ("고치", "고쳐줘"), ("해주", "해줘"), ("으로 하", "으로 해줘"), ("로 하", "로 해줘"))
_JOINED = lazy(r"(?P<end>" + "|".join(k for k, _ in sorted(_ENDS, key=lambda x: -len(x[0]))) + r")고(?:\s*,)?\s+(?!싶)|(?P<sep>\s*,(?!\d)\s*(?:and\s+|then\s+|그리고\s+)?|\s+and (?:then |also )?(?=(?:add|remove|drop|delete|take|change|set|make|raise|lower|increase|decrease|reduce|show)\b)|[.!;]+\s+|\n+|\s+그리고\s+)")


def cut(text: str) -> List[str]:
    """The orders of `text`, each with an ending of its own."""
    out, at = [], 0
    for m in _JOINED.finditer(text):
        end = m.group("end")
        part = text[at:m.start()] + (dict(_ENDS)[end] if end else "")
        if part.strip():
            out.append(part.strip())
        at = m.end()
    if text[at:].strip():
        out.append(text[at:].strip())
    return out


class Shown(NamedTuple):
    change: str
    look: str


_LOOK = lazy(r"^(?:(?:그|그리고|결과(?:를)?|바뀐 ?(?:거|것|결과)(?:를)?|전체(?:를)?|다시)\s*)*(?:표|목록|막대 ?(?:그래프|그림|차트)|그래프|차트|csv|json)(?:로|으로|를|을)?\s*(?:다시 |정리해 ?(?:서 )?)*(?:보여|만들어|정리해|그려|뽑아|내보내|출력해) ?(?:줘|주세요)[\s.!]*$"
             r"|^(?:then |please )*(?:show|give|print|export)(?: me)?(?: it| that| the result| everything)?(?: again)? (?:as |in |to )?(?:a |the )?(?:table|chart|graph|csv|json|list)[\s.!]*$")


def shown(text: str) -> Shown:
    """("수량 30개로 바꿔줘", "표로 보여줘") of a change and a request to see it; ("", "") when it is not that."""
    if len(text) > 300 or not _LOOK.search(text.lower()[-60:].strip()) and not re.search(r"표|목록|그래프|차트|csv|json|table|chart", text.lower()):
        return Shown("", "")
    parts = cut(text)
    if len(parts) < 2 or not _LOOK.match(parts[-1].lower()) or not any(settled.CHANGE.search(p.lower()) or negation._ACTS.search(p.lower()) for p in parts[:-1]):
        return Shown("", "")
    return Shown(", ".join(parts[:-1]), parts[-1])


__all__ = ["Shown", "called_off", "cut", "shown", "spread"]
