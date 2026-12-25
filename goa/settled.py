"""What a message asks of work already merged into main: a question about a value it holds, or a correction of one input.

Pure reading: nothing here writes. The agent answers the question from main, or corrects the input on a new req/<n>
branch so that only what depends on it is computed again. All of it is offline work of skills that own claims
(`Skill.settled`); with an online model the model reads the conversation itself."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import log
from .correction import REQUEST_ID
from .ontology import PROGRESS, REQUEST, SUPERSEDED, Claim, State
from .skills import _QUESTION, _TELL, Skill

_log = log.get("settled")

# The message says it changes a value, so an unnamed or owned one is a correction and not a request of its own.
CHANGE = re.compile(r"말고|아니라|아니고|바꿔|바꾸|바꿀|변경|정정|수정|고쳐|고치|낮춰|낮추|올려|올리|줄여|줄이|늘려|늘리"
                    r"|\b(?:instead|actually|change|lower|raise|increase|decrease|reduce|update|correct|switch)\b")
_CHANGES_IT = re.compile(r"바꿔|바꾸|바꿀|변경|정정|수정|고쳐|고치|\b(?:change|update|correct|switch)\b")
# One more piece of the same kind of work, not a change to the one there is ("별도로 새 견적서도 하나").
_ANOTHER = r"별도(?:로|의)|따로|하나 ?더|또 ?하나|\banother\b|\bseparate(?:ly)?\b|\ba second\b"
_NEW = r"(?:새|새로운|\bnew|\badditional)\s*(?:[^\s,.]+\s+)?"
# Words that point back at the work in progress ("R1", "지금 하는 것").
_REFERS = re.compile(REQUEST_ID + r"|(?:지금|현재) ?(?:하는|하던|진행하는|진행 ?중인)|하던 ?(?:거|것|일|작업)|진행 ?중인"
                     r"|현재 ?(?:요청|작업)|\b(?:current|open|ongoing|this) (?:one|request|task|work)\b|\bin progress\b")
_MAKES = re.compile(r"(?:짜|만들어|작성해|구현해|써|사|그려|준비해|보내) ?(?:줘|주세요|줄래)"
                    r"|^\W*(?:please )?(?:write|make|create|build|draft|buy|get|send|prepare|plan)\b")

# What a question about a value may say besides the name of the value and of the work.
_ASK_EN = frozenset(
    "what whats s is are was were the a an of my our your for in on it this that how much many big long does do did"
    " tell me show give know let i we you can could please now current currently value values number figure amount"
    " come out at again and or still which who when where will be again final result exactly right ok okay so then"
    .split())
_ASK_KO = re.compile(
    r"(?:값|얼마|몇|뭐|뭔|무엇|무슨|어떻게|어떤|언제|누구|누가|어디|알려|말해|보여|확인|지금|현재|다시|좀|그|최종|결과|나온|나와"
    r"|정해진|확정된?|얼마나|정확히|금액|숫자|수치|개|명|원|일|주|시|대|편|회|건|통)?"
    r"(?:은|는|이|가|을|를|의|도|와|과|랑|이랑|하고|그리고|만|으로|로|에|이고|하고)?"
    r"(?:야|이야|예요|이에요|인가요?|인지|이지|지|였지|였어|였나요?|돼요?|되나요?|됐어요?|됐지|있어요?|입니까|인가|냐|니"
    r"|해|줘요?|줄래요?|주세요|해 ?줘요?|해 ?주세요|봐|요)?")


class Reading(NamedTuple):
    """What a message changes on one skill's merged work."""
    skill: Skill
    claims: List[Claim]
    refused: List[str]


def refers_to_open(text: str) -> bool:
    return bool(_REFERS.search(text.lower()))


def another(text: str, skill: Skill) -> bool:
    """Whether a request `skill` owns asks for one more piece of that work ("new quote", "견적서 하나 더")."""
    t = text.lower()
    if re.search(_ANOTHER, t):
        return True
    return any(skill.owns(t[m.end():m.end() + 24]) for m in re.finditer(_NEW, t))


def owners(skills: Iterable[Skill], text: str) -> List[Skill]:
    return [s for s in skills if not s.fallback and s.owns(text)]


def _live(state: State) -> List[Claim]:
    return [c for c in state if c.type not in (REQUEST, PROGRESS) and c.status != SUPERSEDED and "#" not in c.id]


def jobs(skills: Iterable[Skill], state: State) -> List[Skill]:
    """The skills whose finished work `state` holds."""
    held = {c.id for c in _live(state)}
    return [s for s in skills if s.settled and held.intersection(s.produces)]


def named(text: str, among: Sequence[Skill], state: State) -> List[Skill]:
    """The jobs `text` calls by name: one of their request words, or a word only their title has."""
    t = text.lower()
    titles = {s.name: set(re.findall(r"[^\W_]{2,}", s.title_on("", state).lower())) for s in among}
    out = []
    for s in among:
        others = set().union(*[w for n, w in titles.items() if n != s.name])
        if s.owns(text) or any(_at(w, t) is not None for w in titles[s.name] - others):
            out.append(s)
    return out


def _at(name: str, t: str) -> Optional[Tuple[int, int]]:
    """Where `t` says `name`: a whole word in Latin letters, anywhere in Korean (particles attach to the word)."""
    edge = (r"(?<![a-z0-9])", r"(?![a-z0-9])") if re.search(r"[a-z0-9]", name) else ("", "")
    m = re.search(edge[0] + re.escape(name) + edge[1], t)
    return m.span() if m else None


def _asks(t: str) -> bool:
    return bool("?" in t or "？" in t or re.search(_QUESTION, t) or re.search(_TELL, t))


def asked_values(text: str, skills: Sequence[Skill], state: State) -> List[Tuple[Skill, Claim]]:
    """The claims on `state` a question asks the value of ("합계 금액이 얼마야?"), or [].

    Only a question made of names of values, names of the work, and question words is one: "the total for 30 units?"
    and "숙소 근처 맛집 알려줘" ask for something main does not hold."""
    t = text.lower()
    if not _asks(t):
        return []
    held = jobs(skills, state)
    said = named(text, held, state)
    by_name: Dict[str, List[Tuple[Skill, Claim]]] = {}
    for s in said or held:
        for c in _live(state):
            for name in {n.lower().strip() for n in [*s.names(c.id), c.label if s.names(c.id) else ""]}:
                if name:
                    by_name.setdefault(name, []).append((s, c))
    out: List[Tuple[Skill, Claim]] = []
    for name in sorted(by_name, key=lambda n: (-len(n), n)):
        span = _at(name, t)
        if span is not None:
            out += [hit for hit in by_name[name] if hit not in out]
            t = t[:span[0]] + " " + t[span[1]:]
    if not out:
        return []
    about = {w for s in held for w in re.findall(r"[^\W_]+", s.title_on("", state).lower())}
    for s in said:
        about.update(w for trigger in getattr(s, "triggers", ()) for w in trigger.split())
    left = [w for w in re.findall(r"[^\W_]+", t)
            if w not in _ASK_EN and not _ASK_KO.fullmatch(w)
            and not any(w == a or not a.isascii() and w.startswith(a) and _ASK_KO.fullmatch(w[len(a):]) for a in about)]
    if left:
        _log.debug("not a question about a value: %s left of %r", left, text)
        return []
    return out


def corrections(text: str, skills: Sequence[Skill], state: State) -> List[Reading]:
    """The finished jobs on `state` that `text` changes an input of; more than one when it does not say which."""
    held = jobs(skills, state)
    if not held:
        return []
    t = text.lower()
    change = bool(CHANGE.search(t))
    if _asks(t) and not change:
        return []
    own = owners(skills, text)
    if own:
        names = {s.name for s in own}
        if not change or any(another(text, s) for s in own):
            return []  # a request for that work, asked again: all of it is done again
        held = [s for s in held if s.name in names]
    out: List[Reading] = []
    for s in held:
        claims = s.interpret(text, "probe", state, 0)
        refused = s.refused(text)
        said = {c.id for c in claims if any(_at(n.lower(), t) for n in s.names(c.id))}
        there = {c.id for c in claims if state.get(c.id) is not None}
        # without a word of change, a value is a correction only when it is said with the name of an input main has;
        # with one, it is no correction when main never had that condition and nothing says it is one of this work
        if not change and (_MAKES.search(t) or not said & there):
            continue
        if claims and not (said or there or _CHANGES_IT.search(t)):
            continue
        if claims or refused:
            out.append(Reading(s, claims, refused))
    if len(out) > 1:
        said = {s.name for s in named(text, [r.skill for r in out], state)}
        out = [r for r in out if r.skill.name in said] or out
    return out
