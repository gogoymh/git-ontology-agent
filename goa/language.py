"""The language of the answers, changed in the conversation: "영어로 답해줘", "answer in Korean from now on".

It is kept as the claim `pref.language` of this conversation, so reopening it answers the same way. Names and sentences
that work on main holds are written again in the new language in the same commit; every number stays what it was."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from . import inquiry, lists, log, notes, settled
from .patterns import lazy
from .ontology import CONFIRMED, CONSTRAINT, INVALID, Claim, State
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("language")
CLAIM = "pref.language"
_NAMES = {"영어": "en", "영문": "en", "english": "en", "한국어": "ko", "한국말": "ko", "한글": "ko", "국문": "ko", "korean": "ko",
          "일본어": "ja", "japanese": "ja", "중국어": "zh", "chinese": "zh", "스페인어": "es", "spanish": "es", "프랑스어": "fr", "french": "fr", "독일어": "de", "german": "de"}
_ANY = "|".join(_NAMES)
_KO = lazy(rf"^\W*(?:(?:앞으로|이제|이제부터|지금부터|다음부터|그럼|그냥)(?:는|은)?\s+)*(?:(?:모든\s+)?(?:답변|대답|답|설명|말)(?:은|을|도|는)?\s+)?(?:모두\s+|다\s+|계속\s+)?({_ANY})(?:로|으로)\s*(?:만\s*)?"
                 r"(?:답변?|대답|말|얘기|이야기|설명|바꿔?|전환|부탁)?\s*(?:을|를)?\s*(?:해|바꿔|말해|답해|대답해|알려|써|얘기해|전환해|드려|드립니다)?\s*(?:줘요?|주세요|줄래요?|주시겠어요|주실래요|주라|봐|하자|할래|해|요|부탁해요?|부탁합니다|부탁드려요|부탁드립니다)?\W*$", re.IGNORECASE)
_EN = lazy(rf"^\W*(?:(?:from now on|please|ok|okay|now),?\s+)*(?:(?:can|could|would) you (?:please )?)?(?:(?:answer|reply|respond|speak|talk|write|say it|continue)(?: to me| back)?(?: only)? (?:in )?|switch (?:the language )?(?:back )?to |use |in )({_ANY})"
                 r"(?: only)?(?:,? (?:from now on|please|instead|for me))*\W*$", re.IGNORECASE)


def asked(text: str) -> str:
    """The language code a message asks the answers to be in, or ""."""
    if len(text) > 80:
        return ""
    t = " ".join(text.lower().split())
    m = _KO.match(t) or _EN.match(t)
    return _NAMES[m.group(1).lower()] if m else ""


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    code = asked(text)
    if not code:
        return None
    name = {"ko": ("한국어", "Korean"), "en": ("영어", "English")}.get(code)
    say = inquiry._Words(a.lang)
    if name is None and a.llm.offline:
        return notes.tell(a, text, n, "language", say("모델에 연결하지 않은 상태에서는 한국어와 영어로만 답할 수 있습니다.", "Without a model connected I can answer in Korean and English only."))
    if code == a.lang:
        return notes.tell(a, text, n, "language", say(f"이미 {name[0]}로 답하고 있습니다.", f"I am already answering in {name[1]}.") if name
                          else say("이미 그 언어로 답하고 있습니다.", "I am already answering in that language."))
    use(a, code)
    said = "이제부터 이 대화에서는 한국어로 답하겠습니다." if code == "ko" else "From now on I will answer in English in this conversation." if code == "en" \
        else f"From now on I will answer in {next(k for k, v in _NAMES.items() if v == code and k.isascii()).capitalize()} in this conversation."
    main = a.repo.read_state("main")
    pref = Claim(CLAIM, CONSTRAINT, code, "", label="답변 언어" if code == "ko" else "answer language")
    out = notes.keep(a, text, n, "language", said, [pref], rewrite=lambda state: _again(a, state))
    _log.info("answers are in %s from req.%d on (%d claims on main)", code, n, len(main.claims))
    a.reopen()
    return out


def restore(a: "Agent") -> None:
    """Take the language kept in the conversation when it is opened, unless one was asked for on the way in."""
    c = a.repo.read_state("main").get(CLAIM)
    if c is not None and c.status == CONFIRMED and isinstance(c.value, str) and c.value != a.lang and not a.lang_given:
        use(a, c.value)


def use(a: "Agent", code: str) -> None:
    a.lang, a.lang_given = code, False
    a.set_skills()


def _again(a: "Agent", state: State) -> None:
    """The names and the sentences of the work on `state`, in the language of `a`. Numbers, sources and times stay."""
    a._relink([state])  # the lists and the formulas of this conversation, in the new language too
    for skill in settled.jobs(a.skills, state):
        _reword(skill.on(state), state, a.lang)


def worded(skill: Any, state: State, code: str) -> Tuple[Any, State]:
    """`skill` and what it has on `state`, in the language `code`: `state` is the caller's own copy."""
    there = lists.ListSkill(state, skill.name, code, skill.more) if isinstance(skill, lists.ListSkill) else SpecSkill(skill.spec, code, skill.source)
    _reword(there, state, code)
    return there, state


def _reword(skill: Any, state: State, code: str) -> None:
    mine = [c for c in state if "#" not in c.id and skill.names(c.id) and not c.id.startswith(("own.", "req.", "step."))]
    for c in mine:
        if hasattr(skill, "label"):
            named = skill.label(c.id)
            c.label = lists.items_name(code) if c.id.endswith(".items") else c.label if named in ("", c.id) else named
        c.value = lists.basis_in(c.value, code) if c.id.endswith(".basis") else c.value
    words = [c for c in mine if c.id in skill.produces and isinstance(c.value, str) and c.status == CONFIRMED]
    if not words:
        return
    trial = state.copy()
    for c in words:
        trial.get(c.id).status = INVALID
    inquiry._finish(skill, trial)
    for c in words:
        got = trial.get(c.id)
        if got is not None and got.status == CONFIRMED:
            c.value = got.value


__all__ = ["CLAIM", "answer", "asked", "restore", "use"]
