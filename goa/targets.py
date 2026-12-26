"""Which pieces of work a sentence means: "견적", "두 번째 작업", "R1", "둘 다", "견적만 빼고 전부", "everything except the quote".

`read` is the only reader of that. Stopping, correcting, asking how far it is and taking a stop back all ask here, with the
work there is: the names it goes by, in the order it was asked for. What it cannot place it leaves in `rest`, and who calls
decides whether the sentence says anything besides."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, NamedTuple, Sequence, Set, Tuple

from .correction import REQUEST_ID
from .patterns import lazy

MAX_CHARS = 400
NAMED, GROUP, EXCEPT, MANY, MISSING, NONE = "named", "group", "except", "many", "missing", ""


class Work(NamedTuple):
    n: int                    # its request number
    names: Tuple[str, ...]    # lowercase words it goes by
    title: str


class Meant(NamedTuple):
    numbers: Tuple[int, ...]  # the requests meant, in order; those it could be for MANY
    how: str                  # NAMED, GROUP, EXCEPT; MANY: a name several share; MISSING: one that is not there; NONE: no work named
    rest: str                 # the sentence without the words that say which


# words of a title that say nothing about which work it is
_COMMON = frozenset("계산 작업 계획 일정 준비 요약 정리 작성 만들어줘 해줘 짜줘 써줘 작성해줘 만들기 요청 그리고 the a an and of for to my our plan make write create work task calculation please".split())
_ORDER_KO = {w: i for i, w in enumerate(("첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열"), 1)}
_ORDER_EN = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
_THING = r"(?:\s?(?:거|것|건|꺼|작업|요청|일)(?![가-힣]{3}))?"
_JOSA = r"(?:만은|만|은|는|이|가|을|를|도|의|이랑|랑|하고|과|와|건|쪽은|쪽)?"
_SPOT = lazy(rf"(?P<id>{REQUEST_ID})(?:번)?|(?<![\d가-힣])(?P<no>[1-9])번(?!째)(?:\s?(?:작업|요청|일|거|것|건))?"
             rf"|(?:(?P<ko>{'|'.join(_ORDER_KO)})\s?번째|(?<![\d.])(?P<nko>[1-9])\s?번째|(?P<start>맨 ?처음|제일 ?처음|처음)(?=\s?(?:거|것|건|작업|요청|일|시킨))|(?P<last>맨 ?마지막|마지막|맨 ?나중|제일 ?나중)(?:에)?(?:\s?(?:시킨|말한|부탁한))?)(?P<thing>{_THING}){_JOSA}(?![가-힣])"
             rf"|\b(?:the\s+)?(?:(?P<en>{'|'.join(_ORDER_EN)})|(?P<nen>[1-9])(?:st|nd|rd|th)|(?P<enlast>last|latest|most recent))(?:\s+(?:one|task|request|job|piece|thing))?\b")
_LINK = r" ?(?:(?:,|이랑|랑|하고|과|와|그리고|및|and|or|&|\+) ?)?(?:(?:the|my) )?"   # one way to read each blank: a run of names must not be shared out
_MARK = r"⟦\d+⟧"
_MARKS = rf"(?P<m>{_MARK}(?:{_LINK}{_MARK})*)"
_EXCEPT = lazy(rf"{_MARKS}\s*(?:(?:하나\s?)?만)?\s*(?:남기고|남겨\s?(?:두고|놓고|놔두고)|빼고|빼놓고|뺀|두고|놔\s?두고|내버려\s?두고|제외(?:하고|한)?|말고|외에|이외에?|(?:그대로|계속)?\s?(?:계속\s?)?(?:하고|진행하고|살리고|살려두고|유지하고|두고))(?:\s?(?:는|은))?(?=\s|,|$)"
               rf"|{_MARKS.replace('?P<m>', '?P<m2>')}\s*(?:은|는)?\s*(?:(?:취소|중단|중지)(?:하|시키)?지|멈추지|그만두지)\s?(?:말고|않고)"
               rf"|{_MARKS.replace('?P<m>', '?P<m3>')}\s*(?:계속(?:해|하자|할게|진행해)|그대로\s?(?:둬|두자|놔둬|해)|살려\s?둬|남겨\s?(?:둬|줘))\s?(?:줘|주세요|요)?"
               rf"|\b(?:except(?: for)?|but(?: not)?|other than|apart from|besides|excluding|keep(?:ing)?|leav(?:e|ing)|not|continue(?: with)?)\s+(?:only |just )?(?:the\s+|my\s+)?{_MARKS.replace('?P<m>', '?P<m4>')}(?:\s+(?:going|running|open|alone))?")
_COUNT = {"둘": 2, "셋": 3, "넷": 4, "both": 2}
_GROUP = lazy(r"(?<![가-힣])(?:(?P<n>둘|셋|넷)(?:\s?(?P<all>다|모두|전부)|은|는|을|만)?|(?P<rest>나머지|다른\s?(?:거|것|건|작업|일|요청)(?:들)?)(?:은|는|를|을|도)?(?:\s?(?:다|전부|모두|싹))?|(?:지금\s)?(?:하던|하는|진행\s?중인|열린|시킨)?\s?(?:거|것|일|작업)?\s?(?:전부\s?다|모두\s?다|싹\s?다|전부|모두|몽땅|전체|다)|모든\s?(?:거|것|작업|일|요청)?)(?:를|을|은|는)?(?![가-힣])"
              r"|\b(?:(?P<en>both)(?: of (?:them|those|these))?(?: (?:tasks|requests|jobs))?|(?P<rest2>everything else|all (?:the )?(?:others|the rest)|the (?:rest|others|other ones?|other tasks))|all(?: of (?:it|them|that|those|these))?(?: (?:the |my )?(?:tasks|requests|jobs|work))?|everything|every (?:task|request|job|one))\b")


def words_of(title: str) -> List[str]:
    """The words of a title that tell it from other work."""
    return [w for w in re.findall(r"[^\W_]{2,}", title.lower()) if w not in _COMMON]


def _named(t: str, works: Sequence[Work]) -> List[Tuple[int, int, Set[int]]]:
    owners: Dict[str, Set[int]] = {}
    for w in works:
        for name in w.names:
            if len(name) > 1:
                owners.setdefault(name.lower(), set()).add(w.n)
    out: List[Tuple[int, int, Set[int]]] = []
    for name in sorted(owners, key=len, reverse=True):
        if name not in t:
            continue
        pat = rf"\b(?:the\s+|my\s+)?{re.escape(name)}(?:e?s|['’]s)?\b" if name.isascii() else rf"{re.escape(name)}(?:서|표)?{_JOSA}(?![가-힣])"
        for m in re.finditer(pat, t):
            if not any(a < m.end() and m.start() < b for a, b, _ in out):
                out.append((m.start(), m.end(), owners[name]))
    return out


def read(text: str, works: Sequence[Work]) -> Meant:
    """The pieces of `works` that `text` means."""
    t = " ".join(re.sub(r"[⟦⟧]", " ", text.lower()).split())   # the marks below are ours alone
    if not works or len(t) > MAX_CHARS:
        return Meant((), NONE, t)
    every = [w.n for w in works]
    spots: List[Tuple[int, int, Set[int], str]] = [(a, b, s, "name") for a, b, s in _named(t, works)]
    for m in _SPOT.finditer(t):
        g = m.groupdict()
        if any(a < m.end() and m.start() < b for a, b, _, _ in spots):
            continue
        number = re.search(r"\d+", g["id"]) if g["id"] else None
        if number or g["no"]:
            spots.append((m.start(), m.end(), {int(number.group() if number else g["no"])}, "id"))
            continue
        place = _ORDER_KO.get(g["ko"] or "") or _ORDER_EN.get(g["en"] or "") or int(g["nko"] or g["nen"] or 0) or (1 if g["start"] else -1)
        spots.append((m.start(), m.end(), {place}, "order"))
    spots.sort(key=lambda s: s[0])
    marks: List[Set[int]] = []
    out, last, missing, many = [], 0, False, False
    i = 0
    while i < len(spots):
        a, b, who, kind = spots[i]
        if kind == "order":   # "두 번째 견적": the second of those the name after it means
            among, place = every, next(iter(who))
            if i + 1 < len(spots) and spots[i + 1][3] == "name" and not t[b:spots[i + 1][0]].strip():
                among, b = [n for n in every if n in spots[i + 1][2]], spots[i + 1][1]
                i += 1
            hit = among[place - 1:place] if place > 0 else among[-1:]
            missing = missing or not hit
            who = set(hit)
        elif kind == "id":
            missing = missing or not who & set(every)
        out += [t[last:a], f" ⟦{len(marks)}⟧ "]
        marks.append(who)
        last = b
        i += 1
    s = " ".join(("".join(out) + t[last:]).split())
    kept: Set[int] = set()

    def drop(m: "re.Match[str]") -> str:
        for k in re.findall(r"⟦(\d+)⟧", next(g for g in m.groups() if g)):
            kept.update(marks[int(k)])
        return " "
    s, exempt = _EXCEPT.subn(drop, s)
    said: Set[int] = set()
    named = [marks[int(k)] for k in re.findall(r"⟦(\d+)⟧", s)]
    s = re.sub(_MARK, " ", s)
    group = [m for m in _GROUP.finditer(s)]
    s = " ".join(_GROUP.sub(" ", s).split())
    whole = [m for m in group if not (m.group("n") and not m.group("all"))]   # "견적, 급여 둘은": the two just named
    for who in named:
        if len(who) > 1 and not whole:
            many = True
        said |= who
    if missing:
        return Meant((), MISSING, s)
    order = lambda found: tuple(n for n in every if n in found)  # noqa: E731
    if named:
        return Meant(order(said - kept), MANY if many else NAMED, s)
    if exempt:
        return Meant(order(set(every) - kept), EXCEPT, s)
    if whole or group:
        counts = [_COUNT[m.group("n") or m.group("en")] for m in group if m.group("n") or m.group("en")]
        alone = any(m.group("rest") or m.group("rest2") for m in group)   # "나머지" of what?
        if counts and counts[0] != len(every) or alone or not whole:
            return Meant(tuple(every), MANY, s)
        return Meant(tuple(every), GROUP, s)
    return Meant((), NONE, s)


__all__ = ["EXCEPT", "GROUP", "MANY", "MISSING", "Meant", "NAMED", "NONE", "Work", "read", "words_of"]
