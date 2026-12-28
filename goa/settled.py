"""What a message asks of work already merged into main: a question about a value it holds, or a correction of one input.

Pure reading: nothing here writes. The agent answers the question from main, or corrects the input on a new req/<n>
branch so that only what depends on it is computed again. All of it is offline work of skills that own claims
(`Skill.settled`); with an online model the model reads the conversation itself."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import log, numerals
from .patterns import lazy
from .correction import REQUEST_ID
from .ontology import PROGRESS, REQUEST, SUPERSEDED, Claim, State, same_value
from .skills import _QUESTION, _TELL, Skill

_log = log.get("settled")

# The message says it changes a value, so an unnamed or owned one is a correction and not a request of its own.
CHANGE = lazy(r"말고|아니라|아니고|바꿔|바꾸|바꿀|변경|정정|수정|고쳐|고치|낮춰|낮추|올려|올리|줄여|줄이|늘려|늘리|높여|높이|내려|내리|인상|(?<!할)인하|깎아|빼 ?(?:줘|주세요|주라|줄래|자(?![가-힣]))|하나(?:만)? ?더 ?추가|더 ?추가|\d\s?[가-힣]{0,3} ?더 ?필요(?:해|하다|합니다)"
                    r"|적용(?:해|하)|반영(?:해|하)|배로|절반으로|\b(?:doubl|halv|tripl|rais|increas|decreas|lower|reduc)(?:e|ing)\b|\bbump\b|\bcut\b|\badd\b"
                    r"|\b(?:take|knock)\b[^.,;]{0,24}\boff\b|\b(?:instead|actually|change|lower|raise|increase|decrease|reduce|update|correct|switch)\b"
                    r"|\bmake (?:it|that|them|the [a-z]{3,12}) (?:to )?(?:[₩$]?\d|(?:" + numerals._EN_WORD + r")\b)"
                    r"|\bmake (?!an? |me |us |it |up )[a-z]{2,16}(?: [a-z]{2,16})? \d[\d,.]*(?: [a-z]{1,10})?\W*$")
# "아 30개요", "그럼 30개로": nothing but one amount, so it is the new value of what is counted that way.
_ONLY_AMOUNT = lazy(r"^\W*(?:(?:아|어|음|앗|그럼|그러면|아니|아니다|네|넵|응|그냥|정정|그거|그건|그것은?|이거|이건|저거|oh|ok|okay|no|sorry|actually|then|make it|that)[\s,]+)*[₩$]?\d[\d,.]*\s?(?:천만|백만|십만|만|천|억|k|m)?\s?"
                          r"(?:[가-힣]{1,3}?|%|[a-z]+)(?:으로|로|요|이요|예요|이에요|입니다|이야|야)?(?:\s*(?:할게요?|해 ?(?:줘|주세요)|부탁[가-힣]*|please))?\W*$")
# "2박스로 바꿔줘", "make it 30": a change that says nothing but the new amount.
_BARE_CHANGE = lazy(r"^\W*(?:(?:make|set|change|turn) (?:it|that|them) (?:to )?(?:\d[\d,.]*|(?:" + numerals._EN_WORD + r")(?:[\s-](?:" + numerals._EN_WORD + r"))*)(?: [a-z]+)?(?: please)?"
                          r"|\d[\d,.]*\s?[가-힣]{0,4}?(?:으로|로) ?(?:바꿔|변경|수정|고쳐|해) ?[가-힣 ]*)\W*$")
_CHANGES_IT = lazy(r"바꿔|바꾸|바꿀|변경|정정|수정|고쳐|고치|\b(?:change|update|correct|switch)\b")
# One more piece of the same kind of work, not a change to the one there is ("별도로 새 견적서도 하나").
_ANOTHER = r"별도(?:로|의)|따로|하나 ?더|또 ?하나|\banother\b|\bseparate(?:ly)?\b|\ba second\b"
_NEW = r"(?:새|새로운|\bnew|\badditional)\s+"
# Words that point back at the work in progress ("R1", "지금 하는 것").
_REFERS = lazy(REQUEST_ID + r"|(?:지금|현재) ?(?:하는|하던|진행하는|진행 ?중인)|하던 ?(?:거|것|일|작업)|진행 ?중인"
                     r"|현재 ?(?:요청|작업)|\b(?:current|open|ongoing|this) (?:one|request|task|work)\b|\bin progress\b")
_MAKES = lazy(r"(?:짜|만들어|작성해|구현해|써|사|그려|준비해|보내) ?(?:줘|주세요|줄래)"
                    r"|^\W*(?:please )?(?:write|make|create|build|draft|buy|get|send|prepare|plan)\b")

# What a question about a value may say besides the name of the value and of the work.
_ASK_EN = frozenset(
    "what whats s is are was were the a an of my our your for in on it this that how much many big long does do did"
    " tell me show give know let i we you can could please now current currently value values number figure amount"
    " come out at again and or still which who when where will be again final result exactly right ok okay so then"
    .split())
_ASK_KO = lazy(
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
    return any(skill.owns(" ".join(t[m.end():m.end() + 60].split()[:2])) for m in re.finditer(_NEW, t))


def owners(skills: Iterable[Skill], text: str) -> List[Skill]:
    own = [s for s in skills if not s.fallback and s.owns(text)]
    headed = [s for s in own if getattr(s, "heads", lambda _: False)(text)]
    if len(headed) == 1:
        own = headed + [s for s in own if s is not headed[0]]
    if len(own) < 2 or not re.search(r"\d", text) or not _HEAD.match(text):
        return own
    # "구독 손익분기: ..., 서버비 월 500만원": the word for other work is the name of a value of the work the message is headed by
    t, head = text.lower(), _HEAD.match(text).group(1)  # type: ignore[union-attr]
    first = [s for s in own if s.owns(head) and hasattr(s, "read_within")]
    if len(first) != 1:
        return own
    spans = first[0].read_within(text)  # type: ignore[attr-defined]
    inside = lambda m: any(a <= m.start() and m.end() <= b for a, b in spans)  # noqa: E731
    return [s for s in own if s is first[0] or not hasattr(s, "triggers") or not all(
        inside(m) for w in s.triggers for m in re.finditer(re.escape(w), t))]  # type: ignore[attr-defined]


_HEAD = lazy(r"^\W*([^:：\n]{1,40})[:：]")


def _live(state: State) -> List[Claim]:
    return [c for c in state if c.type not in (REQUEST, PROGRESS) and c.status != SUPERSEDED and "#" not in c.id]


_OPENING = lazy(r"[:：]|계산(?!된|한|식)|\bcalculat|\bwork out\b")


def about_held(text: str, among: Iterable[Tuple[Skill, State]]) -> List[Skill]:
    """The skills whose work names what `text` is about in full, though a word in it begins other work too: "연장 수당 값이
    왜 이렇게 나왔어?" of a payslip, "월급을 300만원으로 바꿔줘" of severance pay. A message that opens work is about none."""
    t = text.lower()
    if _OPENING.search(t):
        return []
    return [s for s, state in among if any(c.id in s.produces and len(c.label) > 2 and _at(c.label.lower(), t) for c in _live(state))]


def jobs(skills: Iterable[Skill], state: State) -> List[Skill]:
    """The skills whose finished work `state` holds."""
    held = {c.id for c in _live(state)}
    return [s for s in skills if s.settled and held.intersection(s.produces)]


def named(text: str, among: Sequence[Skill], state: State) -> List[Skill]:
    """The jobs `text` calls by name: one of their request words, or a word only their title has."""
    return [s for s, _ in called(text, [(s, state) for s in among])]


def called(text: str, among: Sequence[Tuple[Skill, State]]) -> List[Tuple[Skill, State]]:
    """`named`, of jobs that are each on a state of their own: some run on their branches, others are on main."""
    t = text.lower()
    titles = [set(re.findall(r"[^\W_]{2,}", s.title_on("", state).lower())) for s, state in among]
    out = []
    for i, (s, state) in enumerate(among):
        others = set().union(*[w for k, w in enumerate(titles) if k != i and among[k][0].name != s.name])
        if s.owns(text) or any(_at(w, t) is not None for w in titles[i] - others):
            out.append((s, state))
    return out


def _at(name: str, t: str) -> Optional[Tuple[int, int]]:
    """Where `t` says `name`: a whole word in Latin letters, anywhere in Korean (particles attach to the word)."""
    edge = (r"(?<![a-z0-9])", r"(?![a-z0-9])") if re.search(r"[a-z0-9]", name) else ("", "")
    m = re.search(edge[0] + re.escape(name) + edge[1], t)
    return m.span() if m else None


def same(a: Optional[Claim], b: Optional[Claim]) -> bool:
    """Whether two claims hold the same settled value."""
    return a is not None and b is not None and a.status == b.status and same_value(a.value, b.value)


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
            out += [hit for hit in by_name[name] if hit[1].id not in {c.id for _, c in out}]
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


_NEW_VALUE = lazy(r"(?:으로|로)\s*(?:다시\s*)?(?:바꿔|바꾸|변경|수정|고쳐|정정|올려|내려|낮춰|늘려|줄여)|\b(?:change|update|raise|lower|switch|set)\b.*\bto\b")


def sets_input(text: str, among: Iterable[Tuple[Skill, State]]) -> List[Skill]:
    """The skills an input of whose work `text` calls by its name and gives a new value."""
    t = text.lower()
    if not _NEW_VALUE.search(t):
        return []
    return [s for s, state in among if any(state.get(c.id) is not None and any(_at(n.lower(), t) for n in s.names(c.id)) for c in s.interpret(text, "probe", state, 0))]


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
        held = [s for s in held if s.name in names] or sets_input(text, [(s, state) for s in held])
    out: List[Reading] = []
    for s in held:
        claims = s.interpret(text, "probe", state, 0)
        refused = s.refused(text, state)
        said = {c.id for c in claims if any(_at(n.lower(), t) for n in [*s.names(c.id), *s.called(c.id)])}
        there = {c.id for c in claims if state.get(c.id) is not None}
        # without a word of change, a value is a correction only when it is said with the name of an input main has;
        # with one, it is no correction when main never had that condition and nothing says it is one of this work
        blamed = [i for i in getattr(s, "blamed", lambda _: [])(text) if state.get(i) is not None]
        if refused and not claims and blamed and not own:
            out.append(Reading(s, claims, refused))  # "할인을 0.15로 해줘": said of an input main has, to be asked about
            continue
        # "배송비 5000원 추가해줘": an input the work can do without, given at last
        late = {c.id for c in claims if c.id in said and "default" not in getattr(s, "_items", {}).get(c.id, {"default": 0}) and state.get(c.id) is None}
        if not change and not late and (_MAKES.search(t) or not said & there) and not (there and _ONLY_AMOUNT.match(t)):
            continue
        if claims and not (said or there or _CHANGES_IT.search(t)):
            continue
        if claims or refused:
            out.append(Reading(s, claims, refused))
    if len(out) > 1:  # work that has an input of that name comes before work that only counts in the same unit
        out = [r for r in out if any(_at(n.lower(), t) for i in getattr(r.skill, "inputs", ())
                                     for n in r.skill.names(i["id"]))] or out
        said = {s.name for s in named(text, [r.skill for r in out], state)}
        out = [r for r in out if r.skill.name in said] or out
    if len(out) == 1 and out[0].claims:   # what the message says besides, and no input took, is said to be left out
        r = out[0]
        out = [r._replace(refused=[*r.refused, *getattr(r.skill, "left_out", lambda *_: [])(text, r.claims)])]
    if not out and _BARE_CHANGE.match(t):
        out = [Reading(s, [], asked) for s in held for asked in [getattr(s, "unplaced", lambda *_: [])(text, state)] if asked][-1:]
    return out


_CUT = lazy(r"(?:[.!?。]+(?=\s|$)|[;\n]+)\s*|\s*,?\s*(?:그리고(?: ?또)?|또한|\band (?:also|then)\b|\balso\b)[\s,]+"
                  r"|(?<=[가-힣])(?:하고|해 ?주고)\s+|\s+and\s+", re.IGNORECASE)
_COMMA = lazy(r"\s*,\s*")
_LEAD = lazy(r"^(?:그리고|또한?|and also|and then|and|also|then)[\s,]+", re.IGNORECASE)


def _reads(skill: Skill, text: str) -> Dict[str, object]:
    return {c.id: c.value for c in skill.interpret(text, "probe", State(), 0)}


_ADDING = lazy(r"((?:추가|제외|삭제|제거|포함))\s?하고$")   # the order of a part, said as one of its own


def split_jobs(text: str, skills: Sequence[Skill]) -> List[str]:
    """The message cut where the work of one skill ends and that of another begins, or [text].

    Each part must be owned by one skill of its own; a piece no skill owns stays with the part before it. A change
    ("수량을 30개로 바꿔줘"), or a cut that would leave a part unsure, keeps the message whole."""
    if len(owners(skills, text)) < 2 or CHANGE.search(text.lower()):
        return [text]
    low = text.lower()  # "Profit and loss" is one name, not two jobs
    whole = [(at.start(), at.end()) for s in skills for w in getattr(s, "triggers", ()) if " and " in w for at in re.finditer(re.escape(w), low)]
    for cut in (_CUT, _COMMA):
        spots = [0] + [m.end() for m in cut.finditer(text) if not any(a < m.end() < b for a, b in whole)] + [len(text)]
        parts: List[Tuple[Optional[Skill], int, int]] = []
        for a, b in zip(spots, spots[1:]):
            own = owners(skills, text[a:b])
            if len(own) > 1:
                break
            if parts and (not own or own[0] is parts[-1][0]):
                parts[-1] = (parts[-1][0], parts[-1][1], b)
            elif parts and parts[-1][0] is None:  # words before the first job belong to it
                parts[-1] = (own[0], parts[-1][1], b)
            elif text[a:b].strip():
                parts.append((own[0] if own else None, a, b))
        else:
            names = [s.name for s, _, _ in parts if s is not None]
            if len(names) < 2 or len(set(names)) != len(names) or len(names) != len(parts):
                continue
            out = [_LEAD.sub("", re.sub(r"(?:[\s,;]|그리고|\band(?: also)?)+$", "", text[a:b]).strip()) for _, a, b in parts]
            if cut is _COMMA and not all(_reads(s, p) for (s, _, _), p in zip(parts, out)):
                continue
            _log.info("split into the work of %s", names)
            return [_ADDING.sub(lambda m: m.group(1) + "해줘", p) for p in out[:-1]] + out[-1:]
    return [text]


def tangled(text: str, skills: Sequence[Skill]) -> List[Skill]:
    """The skills whose values one sentence mixes: two own it and each reads a value the other does not."""
    own = [s for s in owners(skills, text) if s.settled]
    if len(own) < 2 or CHANGE.search(text.lower()) or _asks(text.lower()):
        return []
    read = {s.name: [v for v in _reads(s, text).values() if isinstance(v, (int, float))] for s in own}
    out = [s for s in own if any(v not in read[o.name] for v in read[s.name] for o in own if o is not s)]
    return out if len(out) > 1 else []
