"""Who does a message when a model is connected: GOA itself, or the model.

GOA takes what it can compute for sure: work a value is said for ("견적서: 수량 24개, ..."), a list, a sum that is the whole
sentence, and questions about and corrections of what is settled. A text, code or research goes to the model, whatever its
words name. GOA then reads the message as it does without a model; where that reading finds nothing of its own it raises
`Pass`, nothing is written, and the model gets the message as it was sent."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from . import calculator, confirm, listask, listing, log, opening, ownformula, settled, spoken, texts, todo
from .modelled import ModelledSkill
from .ontology import State
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent

_log = log.get("taking")
butone, frames, reworded, whatif, workmore = later("butone"), later("frames"), later("reworded"), later("whatif"), later("workmore")
apart, chain, daily, everyday, household, instant, plainsums, stats, sums = later("apart"), later("chain"), later("daily"), later("everyday"), later("household"), later("instant"), later("plainsums"), later("stats"), later("sums")


class Pass(Exception):
    """The message is none GOA does itself: the model takes it."""


def leave(a: "Agent", words: Any) -> None:
    """A what-if with a word GOA does not know: the model takes it when one is connected."""
    if getattr(a._now, "side", "") == "goa":
        _log.info("a what-if says %s, which no work here knows: the model takes it", words)
        raise Pass()


# A result that is code, a text, or something looked up.
_WRITTEN = lazy(r"코드|파이썬|자바|스크립트|함수|버그|리팩터|리팩토링|템플릿|저장소|깃허브|엑셀 ?매크로|조사|리서치|검색|번역|요약|초안|문구|블로그|기사|소설|시나리오"
                r"|(?:메일|이메일|편지|문자|공고|글|안내문|공지|사유서|제안서|보고서|소개서|기획서)(?:을|를|도|은)?\s*(?:좀\s*)?(?:하나\s*)?(?:써|쓰|작성|다듬|보내|고쳐)"
                r"|(?<![\w/.])[\w/-]+\.(?:py|js|ts|tsx|rs|go|java|md|json|ya?ml|html|css|sql|sh|csv|c|cpp|rb|toml)\b"
                r"|\b(?:code|python|javascript|script|function|class|bug|refactor|unit tests?|module|repo(?:sitory)?|readme|template|research|investigate|translate|summari[sz]e|draft|essay|blog|article"
                r"|e-?mail)\b", re.IGNORECASE)
_AMOUNT_OF = lazy(r"(?:^|\s)([가-힣]{2,}|[a-z]{3,})(?: of)?\s+[₩$]?\d[\d,.]*\s?(?:천|만|억|k|m)?\s?(?:원|won\b|달러|dollars?\b)")
_COMPUTED = lazy(r"계산|산출|산정|견적|정산|얼마|구해|합계|\b(?:calculat\w*|comput\w*|work out|estimate|how (?:much|many|long)|quote|invoice|total)\b")
# Something is asked for besides the change: a text to write, a list to make, a question.
_MORE = lazy(r"[?？]|추천|정리|요약|작성|만들|(?:짜|써|찾아|알아봐|골라|그려|보내) ?(?:줘|주세요)|알려|보여|조사|비교|번역|설명"
             r"|\b(?:write|draft|make an?|create|find|compare|summari[sz]e|recommend|list|plan|show|tell|explain|suggest|send|translate)\b", re.IGNORECASE)
_CHANGE_WORD = lazy(r"(?:으로|로|을|를|은|는|이|가|도|만|의|에서|까지|라|값|다시|그럼|그러면|그리고|좀|이제|더|덜|씩)"
                    r"|(?:바꿔|바꾸|변경|수정|고쳐|고치|정정|올려|올리|내려|내리|낮춰|늘려|늘리|줄여|줄이|해|하|맞춰|되돌려|취소|추가|빼)\w{0,4}|줘|주세요|부탁\w*|할게\w*"
                    r"|(?:the|a|to|by|from|of|is|are|it|be|now|please|change|update|raise|lower|set|switch|make|increase|decrease|reduce|and|instead|not|value)", re.IGNORECASE)


_SPAN = lazy(r"\d\s?일?\s*(?:부터|에서|~)\s*\d.*(?:며칠|몇 ?일)")   # days from one date to another


def only_corrects(text: str) -> bool:
    """Whether `text` asks for nothing but the new values it says."""
    return len(text) <= 300 and not _MORE.search(text)


def plainly(text: str, skill: Any, state: Any) -> bool:
    """Whether `text` says nothing but a name of a value of `skill`, a number, and that it changes."""
    if not only_corrects(text):
        return False
    t = text.lower()
    for name in sorted((n.lower() for c in state for n in skill.names(c.id)), key=len, reverse=True):
        t = t.replace(name, " ")
    t = re.sub(r"[₩$€]?\d[\d,.]*\s?(?:%p?|[^\W\d_]{1,6})?", " ", t)
    left = [w for w in re.findall(r"[^\W_]+", t) if not re.fullmatch(rf"(?:{_CHANGE_WORD.pattern})+", w, re.IGNORECASE)]
    if left:
        _log.debug("more is said than a new value: %s", left[:6])
    return not left


def written(text: str) -> bool:
    """Whether what `text` asks for is code, a text, or something looked up."""
    return bool(_WRITTEN.search(text[:4000])) or texts.reads(text)


def starts(text: str, skill: Any) -> bool:
    """Whether `text` begins work of `skill` GOA can compute: it says values of it. "워크숍 준비해줘, 예산 50만원" says too
    little: all the rest would be a guess of GOA's, where a model can think about it."""
    if not isinstance(skill, SpecSkill) or not opening._reads(skill, text):
        return False
    t = " ".join(text.lower().split())
    if skill.unread(text):   # a number GOA cannot place: a model reads it, and no default stands in for it
        return False
    if opening._headed(skill, t):
        return True
    if skill._numbers(text.lower()).loose or not opening.opens(text, skill) or opening._ELSE.search(opening._without(skill, t)):
        return False
    if _COMPUTED.search(t):
        return True
    said = sum(c.value is not None for c in skill.interpret(text, "probe", State(), 0))
    return said >= min(2, len(skill.inputs)) and not any(_strange(clause, skill) for clause in re.split(r"[,.;\n](?!\d)", t))


def _strange(clause: str, skill: Any) -> bool:
    """Whether `clause` gives an amount a name the work does not know: "단가 15000원" of an event."""
    m = _AMOUNT_OF.search(clause)
    return m is not None and not any(w.endswith(m.group(1)) for w in skill._mention_words)


def takes(a: "Agent", text: str) -> bool:
    """Whether GOA reads `text` first, with a model connected."""
    if text and a.n and confirm.reads(a, text):   # "한 줄로 요약해줘" about the work there is
        return True
    if text and a.n and reworded.reads(a, text):   # "의자랑 책상 둘 다 하나씩 추가"
        return True
    if text and a.n and butone.reads(a, text):   # "회의 준비 빼고 다 했어"
        return True
    if text and a.n and workmore.reads(a, text):   # "택시는 환불받았어" about the list there is
        return True
    if text and a.n and spoken.reads(a, text):   # "보고서 쓰기 끝" names what was to be done, and asks for no text
        return True
    if text and a.n and frames.reads(a, text):   # "수량 30 기준으로는 합계가 얼마야?", "can you set the quantity to 30?"
        return True
    if not text or len(text) > 2000 or written(text) and not todo.lists(text):
        return False
    if todo.lists(text):   # "할 일: 보고서 쓰기, 메일 보내기" is to be kept, not written
        return True
    if a.n and whatif.reads(a, text):   # "거기에 할인 10%까지 하면?", "40개는?"
        return True
    if a.waits_for_goa() or a.goa_work():
        return True
    said = a.in_digits(text).text   # "1억 5천" is one number for a loan too
    if any(starts(x, s) for x in dict.fromkeys((str(text), str(said))) for s in settled.owners(a.goa_skills, x)) or listing.begins(text, a.goa_skills) or ownformula.read(text) is not None:
        return True
    if todo.about(a, text) or chain.read(a, text) is not None:
        return True
    if several(a, text):
        return True
    if _SPAN.search(text) and plainsums.answer(text, a.lang):
        return True
    return len(text) <= 400 and any(read(text, a.lang) for read in (daily.answer, household.answer, listask.once, calculator.answer, stats.answer, everyday.answer, instant.answer, sums.answer))


def several(a: "Agent", text: str) -> bool:
    """Whether `text` asks for several pieces of work and GOA computes every one: one of them says enough to begin on its
    own, and the rest say a value of theirs and nothing besides."""
    if len(text) > 400:
        return False
    skills = a.goa_skills
    parts = apart.split(text, skills)
    if len(parts) == 1 and parts[0] == text:
        parts = settled.split_jobs(text, skills)
        if len(parts) == 1:
            return False
    sure = False
    for p in parts:
        own = settled.owners(skills, p)
        if any(starts(p, s) for s in own) or listing.begins(p, skills):
            sure = True
        elif not apart.compares(p) and not any(isinstance(s, SpecSkill) and opening._reads(s, p) and not s.unread(p) and not s._numbers(p.lower()).loose
                                               and opening.opens(p, s) and not opening._ELSE.search(opening._without(s, p.lower())) for s in own):
            return False
    return sure


_AGAIN = lazy(r"다시|재시도|이어서|계속|마저|한 ?번 ?더|\b(?:again|retry|try|continue|carry on|go on|once more|please)\b", re.IGNORECASE)
_ASKING = lazy(r"해 ?(?:줘|주세요|봐|보자|줄래)|부탁(?:해|합니다)?|\bit\b|\bthat\b")


def repeats(text: str, earlier: str) -> bool:
    """Whether `text` sends `earlier` again: the same words but for "again", or nothing but "try again"."""
    said = lambda t: set(re.findall(r"\w+", _AGAIN.sub(" ", t.lower())))  # noqa: E731
    new, old = said(text), said(earlier)
    if not _ASKING.sub(" ", _AGAIN.sub(" ", text.lower())).strip(" .!?~,") and _AGAIN.search(text):
        return True
    return bool(new) and len(new & old) * 10 >= 7 * max(len(new), len(old))


__all__ = ["ModelledSkill", "Pass", "only_corrects", "plainly", "repeats", "several", "starts", "takes", "written"]
