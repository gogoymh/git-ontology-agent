"""What goa.speech judges to be no value of this work: something heard ("경쟁사는 12000원이래"), and advice asked for
("30개로 바꾸는 게 좋을까?").

What was heard is kept as one Finding claim (`heard.<n>`) with the request it came from, and the value there is stays. For
advice the results of the change are worked out in memory. Both answers say in one line how to make the change. This runs
before anything reads a value out of the message, with or without a model."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Tuple

from . import i18n, inquiry, limits, log, notes, settled, speech
from .intake import Message, whole
from .ontology import FINDING, Claim
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("heard")

PREFIX = "heard."
_ASKS = lazy(r"얼마|몇|뭐|무엇|어땠|알려|\bwhat\b|\bhow (?:much|many)\b")


_BOUND = lazy(r"까지(?:만|밖에)?\s*(?:된|가능|괜찮|낼|쓸)|이하(?:로|여야)|이내(?:로|여야)|넘(?:으면|기면)|\b(?:at most|no more than|up to|not over)\b")


class Hit(NamedTuple):
    job: "inquiry.Job"
    claims: List[Claim]
    refused: List[str]


def _hit(a: "Agent", text: str) -> Optional[Hit]:
    """The work whose input `text` says a value of: the one it names, else the only one that counts in that unit."""
    t = text.lower()
    own = {s.name for s in settled.owners(a.skills, text)}
    jobs = [j for j in a._jobs() if not own or j.skill.name in own]
    found: List[Tuple[int, Hit]] = []
    for job in jobs:
        state = job.state
        claims = [c for c in job.skill.interpret(text, "probe", state, 0) if state.get(c.id) is not None or any(settled._at(x.lower(), t) for x in job.skill.names(c.id))]
        refused = job.skill.refused(text, state)
        said = sum(any(settled._at(x.lower(), t) for x in job.skill.names(c.id)) for c in claims)
        if claims or refused:
            found.append((said, Hit(job, claims, refused)))
    if not found:
        return None
    best = max(k for k, _ in found)
    return next(h for k, h in found if k == best)


def _now(hit: Hit, say: "inquiry._Words") -> str:
    skill, state = hit.job.skill, hit.job.state
    rows = [(state.get(c.id).label or c.id, say.value(skill, c.id, state.get(c.id).value)) for c in hit.claims if state.get(c.id) is not None and state.get(c.id).value is not None]
    if not rows:
        return ""
    return say(" ".join(f"{i18n.josa(k, '은/는')} 지금 {v}입니다." for k, v in rows), " ".join(f"The {k} is {v} now." for k, v in rows))


def _how(hit: Hit, say: "inquiry._Words") -> str:
    """One line on how to use the value after all."""
    if not hit.claims:
        return ""
    c, skill = hit.claims[0], hit.job.skill
    label, value = c.label or c.id, say.value(skill, c.id, c.value)
    return say(f"이 값으로 바꾸려면 ‘{i18n.josa(label, '을/를')} {i18n.josa(value, '으로/로')} 바꿔줘’라고 보내 주세요.",
               f"To use it, say “change the {label} to {value}”.")


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    said = speech.judge(text)
    say = inquiry._Words(a.lang)
    if said.kind == speech.HEARD:
        return _heard(a, text, n, said.whose, say)
    if said.kind == speech.OPINION:
        return _advice(a, text, n, say)
    if said.kind in speech.UNDECIDED:
        return None if limits.states(text) else _undecided(a, text, n, said, say)
    return _recalled(a, text, n, say)


def _heard(a: "Agent", text: str, n: int, whose: str, say: "inquiry._Words") -> Optional[List["Answer"]]:
    hit = _hit(a, text)
    if hit is None and (a.llm.offline or not _known_in(a, text)):
        return None
    labels = ", ".join(c.label or c.id for c in hit.claims) if hit else ""
    label = " ".join(filter(None, [whose, labels])) or say("들은 말", "what you heard")
    now, how = (_now(hit, say), _how(hit, say)) if hit else ("", "")
    if _BOUND.search(text.lower()):   # "30만원까지만 된대": the most it may come to, no value of the unit price
        labels, now, how = say("한도", "limit"), "", say("한도로 정하려면 ‘합계는 30만원을 넘으면 안 돼’처럼 보내 주세요.", "To set it as a limit, say something like “keep the total under 300000”.")
        label = " ".join(filter(None, [whose, labels]))
    _log.info("req.%d is something heard: kept, no value changed", n)
    return notes.keep(a, text, n, "heard", " ".join(filter(None, [
        say("들은 내용으로 기억해 두고 값은 바꾸지 않았습니다.", "I noted that as something you heard and changed no value."), now, how])),
        [Claim(f"{PREFIX}{n}", FINDING, " ".join(whole(text).split())[:200], label=label)])


def _advice(a: "Agent", text: str, n: int, say: "inquiry._Words") -> Optional[List["Answer"]]:
    hit = _hit(a, text)
    if hit is None or not isinstance(hit.job.skill, SpecSkill):
        if a.llm.offline or not _known_in(a, text):
            return None
        return notes.tell(a, text, n, "advice", say("아직 정하신 말씀이 아니라서 값은 바꾸지 않았습니다. 바꾸려면 ‘바꿔줘’라고 보내 주세요.",
                                                    "That was no decision yet, so I changed nothing. Say “change it” when you want it."))
    got = inquiry.suppose(text.lower(), hit.job, hit.claims, hit.refused, say)
    return notes.tell(a, text, n, "advice", " ".join(filter(None, [got, _how(hit, say)])), hit.job.ref) if got else None


_NOT_YET = {
    speech.CALLED_OFF: ("취소된 계획이라 값은 바꾸지 않았습니다.", "That plan was called off, so I changed no value."),
    speech.MISTAKEN: ("잘못 알고 계셨던 값이라 쓰지 않았습니다.", "That was a mistaken value, so I did not use it."),
    speech.MAYBE: ("아직 정하신 값이 아니라서 바꾸지 않았습니다.", "That is only a possibility, so I changed no value."),
    speech.LATER: ("나중 값으로 기억해 두고 지금 값은 바꾸지 않았습니다.", "I noted that as a later value and left today's value as it is."),
    speech.NEARLY: ("실제로 일어난 일이 아니라서 값은 바꾸지 않았습니다.", "It did not happen, so I changed no value."),
    speech.BOOKED: ("예약된 것은 아직 나가지 않아서 값은 바꾸지 않았습니다.", "What is reserved has not left yet, so I changed no value."),
    speech.NOT_FINAL: ("아직 확정된 값이 아니라서 바꾸지 않았습니다.", "That value is not final yet, so I changed nothing."),
    speech.ANOTHER: ("이 일의 값이 아니라 다른 것의 값으로 이해해서 바꾸지 않았습니다.", "I took that as a value of something else and changed nothing."),
    speech.ALLOWED: ("괜찮은 범위로 이해했고 값은 바꾸지 않았습니다.", "I took that as what would be fine and changed no value."),
}


def _undecided(a: "Agent", text: str, n: int, said: "speech.Said", say: "inquiry._Words") -> Optional[List["Answer"]]:
    """A value that is not decided. One of a later time is kept with its time; for the others the message is only answered."""
    hit = _hit(a, text)
    if hit is None and not settled.owners(a.skills, text) and (a.llm.offline or not _known_in(a, text)):
        return None
    now, how = (_now(hit, say), "" if said.kind == speech.MISTAKEN else _how(hit, say)) if hit else ("", "")
    told = " ".join(filter(None, [say(*_NOT_YET[said.kind]), now, how]))
    _log.info("req.%d tells a value that is not decided (%s): nothing changed", n, said.kind)
    if said.kind != speech.LATER:
        return notes.tell(a, text, n, said.kind, told)
    labels = ", ".join(c.label or c.id for c in hit.claims) if hit else ""
    return notes.keep(a, text, n, "heard", told, [Claim(f"{PREFIX}{n}", FINDING, " ".join(whole(text).split())[:200],
                                                         label=" ".join(filter(None, [said.whose, labels])) or say("나중 계획", "a later plan"))])


def _known_in(a: "Agent", text: str) -> bool:
    """Whether `text` names a value the conversation holds, for work a model did."""
    from .dialog import _known, _would_change  # it asks this module first
    t = text.lower()
    return any(settled._at(name, t) for name in _known(a)) or _would_change(a, text)


def _recalled(a: "Agent", text: str, n: int, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """"경쟁사 단가가 얼마라고 했지?": what was heard, never the value of this work."""
    t = text.lower()
    if len(t) > 120 or not _ASKS.search(t):
        return None
    whose = next((g for m in (speech._BY_OTHERS.search(t + " "), speech._BACK_THEN.search(t + " "), speech.LATER_WORD.search(t + " ")) if m for g in m.groups() if g), "")
    if not whose:
        return None
    words = [w for w in re.sub(r"^(?:our|the|a|my) ", "", whose).split()]
    rows = [c for c in notes.kept(a.repo.read_state("main"), PREFIX) if all(w in c.label.lower() for w in words)]
    named = [c for c in rows if any(w in t for w in c.label.lower().replace(whose, " ").replace(",", " ").split())]
    rows = named or rows
    if not rows:
        return None
    lines = [say(f"{say.nth(c.from_)}에서 이렇게 말씀하셨습니다: ‘{c.value}’.", f"You told me this in {say.nth(c.from_)}: “{c.value}”.") for c in rows[-3:]]
    return notes.tell(a, text, n, "heard", " ".join([*lines, say("이 값은 계산에 쓰지 않았습니다.", "It is not part of any calculation.")]))


def without(text: str) -> Tuple[str, List[str]]:
    """(`text` without the sentences that only tell something heard, those sentences), when the rest asks for a change."""
    before = speech.believed(text)
    if before:
        return Message(text[len(before):], whole(text), getattr(text, "redacted", False)), [before.strip(" ,")]
    parts = speech.clauses(text)
    if len(parts) < 2:
        return text, []
    held = [p for p in parts if speech.judge(p).kind in (speech.HEARD, *speech.UNDECIDED)]
    rest = [p for p in parts if p not in held]
    if not held or not any(speech.ORDER.search(p.lower()) or settled.CHANGE.search(p.lower()) for p in rest):
        return text, []
    return Message(" ".join(rest), whole(text), getattr(text, "redacted", False)), held


__all__ = ["PREFIX", "answer", "without"]
