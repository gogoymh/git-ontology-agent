"""Finished work shown in the other language: "영어로 보여줘", "show it in Korean". The conversation keeps its own language, and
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
_EN = lazy(r"^\W*(?:please |can you |could you )*(?:show|give|display|let me see)(?: me)? (?P<what>[a-z ]{1,30}?) in (?P<lang>english|korean)(?: please)?\W*$")


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    m = _KO.match(t) or _EN.match(t) if len(t) <= 80 else None
    if m is None:
        return None
    code, what = "en" if m.group("lang") in ("영어", "영문", "english") else "ko", m.group("what").strip()
    main = a.repo.read_state("main")
    held = [s for s in settled.jobs(a.skills, main) if isinstance(s, SpecSkill) and s.name not in {x.skill.name for x in a.open_tasks()}]
    named = settled.named(what, held, main) if what else []
    if what and not named and not re.fullmatch(r"(?:이거|이것|이걸|그거|그걸|결과|이 결과|방금 거|it|this|that|the results?|everything)(?:를|을|도|만)?", what):
        return None
    chosen = named or sorted(held, key=lambda s: max((notes.request_of(c.from_) for c in main if s.names(c.id)), default=0))[-1:]
    if not chosen:
        return None
    say, out = inquiry._Words(code), []
    for skill in chosen[:3]:
        there, state = language.worded(skill, main.copy(), code)
        rows = [say.named(there, state, c.id, c.value) for c in state if "#" not in c.id and (c.id in there.produces or c.id in there._items) and c.status == "confirmed" and c.value is not None]
        out.append(f"{there.title_on('', state)}\n" + "\n".join(f"- {x}" for x in rows))
    _log.info("req.%d: %s shown in %s", n, [s.name for s in chosen], code)
    return notes.tell(a, text, n, "handover", "\n\n".join(out))


__all__ = ["answer"]
