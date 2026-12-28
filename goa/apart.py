"""One message that asks for several pieces of work, cut into one message for each.

    견적은 수량 20개 단가 15000원, 급여는 기본급 300만원          a quote, a payslip
    견적 두 개 만들어줘. 하나는 수량 10개 단가 2만원, 하나는 ...   two quotes
    A사 견적은 수량 10개 ..., B사 견적은 수량 30개 ...            two quotes, each with its name
    대출 두 개 비교해줘: 1억 연 4% 20년, 1억 연 3.5% 30년        two loans, and the two side by side
    민수랑 영희 급여 계산해줘. 민수는 기본급 300만원, 영희는 ...   the pay of two people, one list

A cut stands only when the skill that owns each part reads its own values in it and nothing with a number is left over, so
no number of one piece ever reaches another."""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Sequence, Tuple

from . import log, settled
from .intake import Message
from .patterns import lazy
from .specskill import SpecSkill

_log = log.get("apart")
MAX_CHARS = 600
MAX_PARTS = 6
_BOUND = r"(?:^|(?<=[,.;:\n])|(?<=이고)|(?<=고)|(?<=그리고)|(?<=\band)|(?<=이며))\s*"
# what ends a clause of values and holds none itself
_TAIL = lazy(r"(?:[\s,.;!~]|그리고|\band\b|이고요?|이며|(?:으로|로)\s*(?:각각\s*)?(?=계산|만들|해|작성|뽑)|(?:이야|야|이에요|예요|입니다)(?=[\s.,!]*$)|에요|(?<=[원개%\d])(?:이고|고|하고)(?=[\s,]*$)"
             r"|(?:각각|따로(?: ?따로)?|둘 ?다|셋 ?다|넷 ?다|모두|전부|다|같이|한 ?번에|한꺼번에)?\s*(?:계산|작성|정리|처리|준비)?\s*(?:만들어|뽑아|내|해|부탁)\s?(?:줘|주세요|줄래요?|해요?|드려요|드립니다)"
             r"|\b(?:please|(?:calculate|work out|do|make) (?:both|all|them|each)(?: of them)?)\b)+$", re.IGNORECASE)
_NUM = {"두": 2, "세": 3, "네": 4, "다섯": 5, "two": 2, "three": 3, "four": 4, "five": 5}
_MANY = lazy(r"(?P<ko>두|세|네|다섯|[2-6])\s?(?:개|건|장|부|가지)|\b(?P<en>two|three|four|five|[2-6]) (?=[a-z])", re.IGNORECASE)
_ONE_OF = lazy(r"(?:^|(?<=[\s,.;:]))(?:(?:다른 ?|또 ?|나머지 ?)?하나|한 ?(?:개|건|장)|나머지|(?:첫|두|세|네) ?번째(?: ?(?:것|거))?)(?:은|는)\s+"
               r"|\b(?:one|another|the other|the (?:first|second|third|fourth)(?: one)?)\b(?: is| was)?(?:\s*[:,]| for| with| at)?\s+", re.IGNORECASE)
_COMPARE = lazy(r"비교|\bcompar", re.IGNORECASE)
_PAY = lazy(r"급여|월급|인건비|급료|\b(?:payroll|payslips?|salaries|wages)\b", re.IGNORECASE)
_PERSON = lazy(r"(?:^|(?<=[\s,.;]))(?P<who>[가-힣]{2,5}?|[A-Za-z][a-z]{1,14})(?:이|가|은|는|씨는)?(?: is| gets?)?\s+(?:월 ?)?(?:기본급(?:이|은)?|월급(?:이|은)?|급여(?:가|는)?|base pay(?: of)?)\s*(?P<n>[₩$]?\d[\d,.]*\s?[천백]?만?\s?원?)", re.IGNORECASE)
_NOBODY = frozenset(("직원", "급여", "월급", "기본급", "그리고", "사람", "견적", "퇴직금", "pay", "base", "with", "and", "payslip", "a", "연장", "계산"))


class Piece(Message):
    """One of the pieces of work a message was cut into."""


class _Head(NamedTuple):
    skill: Any
    word: str
    name: str
    start: int
    end: int


def split(text: str, skills: Sequence[Any]) -> List[str]:
    """The parts of `text`, each a message of its own, or [text]."""
    if len(text) > MAX_CHARS or not re.search(r"\d", text) or settled.CHANGE.search(_plain(text)):
        return [text]
    out = _people(text) or _topics(text, skills) or _several(text, skills)
    if not out:
        return [text]
    _log.info("cut into %d pieces of work: %s", len(out), [str(x) for x in out])
    return out


def _plain(text: str) -> str:
    return re.sub(r"하나 ?더|또 ?하나", " ", text.lower())


def _specs(skills: Sequence[Any]) -> List[Any]:
    return [s for s in skills if isinstance(s, SpecSkill) and s.settled and "@" not in s.name and not hasattr(s, "items")]


def _clean(body: str) -> str:
    return _TAIL.sub("", body.strip(" \t\n,.;:"))


def _heads(text: str, skills: Sequence[Any]) -> List[_Head]:
    """Where `text` turns to a piece of work: its request word with 은/는, at the start of a clause, a name before it or not."""
    out: List[_Head] = []
    for s in _specs(skills):
        for w in s.triggers:
            if w not in text.lower() or w.isascii():
                continue
            pat = rf"{_BOUND}(?:(?P<name>(?:[A-Za-z][\w-]{{0,14}}|[가-힣]{{1,10}}?)(?:사|네|용)?)\s+)?{re.escape(w)}(?:서|표)?(?:\s?계산)?(?:은|는)\s+"
            out += [_Head(s, w, m.group("name") or "", m.start(), m.end()) for m in re.finditer(pat, text, re.IGNORECASE)]
            lead = re.match(rf"\s*{re.escape(w)}(?:서|표)?(?:\s?계산)?\s*[:：]\s*", text, re.IGNORECASE)   # "견적서: 수량 20개, 단가 15000원이고 급여는 ..."
            out += [_Head(s, w, "", *lead.span())] if lead else []
    out.sort(key=lambda h: (h.start, -h.end))
    return [h for k, h in enumerate(out) if not k or h.start >= out[k - 1].end]


def _message(word: str, name: str, body: str, said: str) -> str:
    colon = f"{word}: " if word.isascii() else f"{word}{'서' if word == '견적' else ' 계산'}: "
    return Piece(f"{name + ' ' if name else ''}{colon}{body}", said.strip())


def _holds(skill: Any, body: str, word: str) -> bool:
    """Whether all `body` says are values of `skill`."""
    said = f"{word}: {body}"
    return bool(settled._reads(skill, said)) and not skill.refused(said) and [s.name for s in settled.owners([skill], said)] == [skill.name]


def _topics(text: str, skills: Sequence[Any]) -> List[str]:
    heads = _heads(text, skills)
    if not 2 <= len(heads) <= MAX_PARTS or re.search(r"\d", text[:heads[0].start]) or re.search(r"[?？]|얼마", text[:heads[0].end]):
        return []
    first = heads[0]
    if not first.start and first.skill.owns(text):
        from .ontology import State
        read = {c.id for c in first.skill.interpret(text, "probe", State(), 0) if c.value is not None and c.source_ref != "default"}
        given = {w for cid, words in first.skill._num_keywords if cid in read for w in words}
        heads = [first, *(h for h in heads[1:] if h.name or h.word not in given)]
        if len(heads) < 2:
            return []
    keys = [(h.skill.name, h.name.lower()) for h in heads]
    if len(set(keys)) < len(keys):
        return []
    out = []
    for h, end in zip(heads, [*(x.start for x in heads[1:]), len(text)]):
        body = _clean(text[h.end:end])
        if not re.search(r"\d", body) or not _holds(h.skill, body, h.word):
            return []
        out.append(_message(h.word, h.name, body, text[h.start:end]))
    return out


def _several(text: str, skills: Sequence[Any]) -> List[str]:
    """As many pieces of one kind of work as the message counts, each said after "하나는" or between commas."""
    many = _MANY.search(text)
    if not many:
        return []
    want = _NUM.get((many.group("ko") or many.group("en")).lower()) or int(many.group("ko") or many.group("en"))
    first = _ONE_OF.search(text)
    head, colon, listed = text.partition(":")
    lead = text[:first.start()] if first else head
    if not first and not colon or many.end() > len(lead) or re.search(r"\d", lead[:many.start()] + lead[many.end():]):
        return []
    own = [s for s in _specs(skills) if s.owns(re.sub(r"s\b", "", lead.lower())) or s.owns(lead)]
    if len(own) != 1:
        return []
    skill = own[0]
    word = next((w for w in skill.triggers if w in lead.lower() and not w.isascii()), None) or next(w for w in skill.triggers if w.isascii() == text.isascii())
    if first:
        spots = [m.span() for m in _ONE_OF.finditer(text)]
        bodies = [(text[b:c], text[a:c]) for (a, b), c in zip(spots, [*(a for a, _ in spots[1:]), len(text)])]
    else:
        bodies = [(x, x) for x in re.split(r"\s*(?:,(?!\d{3}(?!\d))|\n|;|그리고)\s*", listed.strip(" .")) if x]
    if len(bodies) != want:
        return []
    out = []
    for body, said in bodies:
        body = _spelled(_clean(body), skill)
        if not _holds(skill, body, word):
            return []
        out.append(_message(word, "", body, said))
    if _COMPARE.search(lead):
        out.append(Message(f"{word} {many.group()} 비교해줘" if not text.isascii() else f"compare the {many.group('en')} {word}s", lead.strip()))
    return out


def compares(part: str) -> bool:
    """Whether `part` is the comparison `split` adds after the pieces of work it cut."""
    return bool(_COMPARE.search(part)) and not re.search(r"\d\s?(?:원|%|won)", part)


def _spelled(body: str, skill: Any) -> str:
    """"1억 연 4% 20년" as amounts that say what they are."""
    body = re.sub(r"(\d\s?(?:천만|백만|십만|만|천|억))(?=\s|,|$)", r"\1원", body)
    rate = next((w for i in skill.inputs for w in ("금리", "이율") if w in i.get("keywords", ())), "")
    return re.sub(r"(?<![가-힣])연\s?(?=\d[\d.]*\s?%)", rate + " ", body) if rate else body


def _people(text: str) -> List[str]:
    """The pay of several people is one list: a base pay for each."""
    if not _PAY.search(text) or re.search(r"[?？]|시간|\bhours?\b|%", text):
        return []
    rows: List[Tuple[str, str]] = [(m.group("who"), m.group("n").strip()) for m in _PERSON.finditer(text) if m.group("who").lower() not in _NOBODY]
    if len(rows) < 2 or len({w for w, _ in rows}) < len(rows) or len(re.findall(r"\d[\d,.]*", text)) > len(rows) + bool(re.search(r"\d\s?명", text)):
        return []
    return [Message(("Payroll: " if text.isascii() else "급여 계산: ") + ", ".join(f"{w} {n}" for w, n in rows), text)]


__all__ = ["Piece", "compares", "split"]
