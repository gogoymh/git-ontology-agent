"""Work shown in the other language: "영어로 보여줘", "show it in Korean". The conversation keeps its own language, and
nothing is stored."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, Optional

from . import inquiry, language, lists, log, notes, settled
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("handover")
_KO = lazy(r"^\W*(?P<what>.{0,30}?)\s*(?P<lang>영어|영문|한국어|한글|국문)로\s*(?:다시\s*|한번\s*|좀\s*)?(?:보여|바꿔서?\s?보여|옮겨서?\s?보여|표시해|정리해|볼\s?수|보고\s?싶)[가-힣 ]*\W*$")
# "견적서 보여줘", "show me the quote": the work there is, in the language of the conversation, and no second one with usual values
_SHOW = lazy(r"^\W*(?:(?:그럼|아까|지금|현재|방금|만든|만들어 ?(?:준|둔)|내|우리|그|이|저장(?:된|한))\s+)*(?P<what>[^\d,:?？]{1,24}?)(?:을|를|만|은|는|이)?\s*(?:(?:다시|한 ?번|좀|전체|전부|다|내용|결과)(?:을|를)?\s*)*(?:보여|띄워|불러)\s?(?:줘|주세요|줄래|줄래요|달라)[요]?\W*$"
             r"|^\W*(?:please |can you |could you )*(?:show|give|let|display|open|pull up)(?: me| us)?(?: see)? (?:the |my |our |that |this )?(?:current |whole |full |latest )?(?P<what2>[a-z ]{2,30}?)(?: again| so far| now| please)*\W*$")
_EN = lazy(r"^\W*(?:please |can you |could you )*(?:show|give|display|let me see)(?: me)? (?P<what>[a-z ]{1,30}?) in (?P<lang>english|korean)(?: please)?\W*$")


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    m = _KO.match(t) or _EN.match(t) if len(t) <= 80 else None
    if m is None:
        return _again(a, t, text, n)
    code, what = "en" if m.group("lang") in ("영어", "영문", "english") else "ko", m.group("what").strip()
    held = [j for j in a._jobs() if isinstance(j.skill, SpecSkill)]
    hits = [s for s, _ in settled.called(what, [(j.skill, j.state) for j in held])] if what else []
    named = [j for j in held if j.skill in hits]
    if what and not named and not re.fullmatch(r"(?:이거|이것|이걸|그거|그걸|결과|이 결과|방금 거|it|this|that|the results?|everything)(?:를|을|도|만)?", what):
        return None
    chosen = named or sorted(held, key=lambda j: max((notes.request_of(c.from_) for c in j.state if j.skill.names(c.id)), default=0))[-1:]
    if not chosen:
        return None
    _log.info("req.%d: %s shown in %s", n, [j.skill.name for j in chosen], code)
    return _shown(a, text, n, chosen, code)


def _again(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    """The work there is, when the message is its name and a word for showing it, and nothing else."""
    m = _SHOW.match(t) if len(t) <= 60 else None
    what = (m.group("what") or m.group("what2")).strip() if m else ""
    jobs = [j for j in a._jobs() if type(j.skill) is SpecSkill] if what else []
    chosen = [j for j in jobs if _is_name(what, j)]
    if not chosen:
        return None
    _log.info("req.%d: %s shown as it is, nothing opened", n, [j.skill.name for j in chosen])
    return _shown(a, text, n, chosen[:1], "ko" if inquiry._Words(a.lang).ko else "en")


def _is_name(what: str, job: "inquiry.Job") -> bool:
    title = job.skill.title_on("", job.state).lower()
    return what in (title, job.skill.kind_title.lower()) or any(what in (w, w + "서", w + "표", w + " 작업", w + " 결과") for w in job.skill.triggers)


def _shown(a: "Agent", text: str, n: int, chosen: List["inquiry.Job"], code: str) -> List["Answer"]:
    say, out = inquiry._Words(code), []
    for job in chosen[:3]:
        there, state = language.worded(job.skill, job.state.copy(), code)
        rows = [say.named(there, state, c.id, c.value) for c in state if "#" not in c.id and (c.id in there.produces or c.id in there._items) and c.status == "confirmed" and c.value is not None]
        out.append(f"{there.title_on('', state)}\n" + "\n".join(f"- {x}" for x in rows))
    return notes.tell(a, text, n, "handover", "\n\n".join(out), chosen[0].ref)


__all__ = ["answer"]
