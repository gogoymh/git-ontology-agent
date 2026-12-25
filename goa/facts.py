"""What the user tells about the work that nothing is computed from: "고객사 이름은 한빛상사야", "납기는 1월 15일까지야".

Each is one Assumption claim (`fact.<n>`) with the request it came from. It is answered when asked, corrected when told
again under the same name, and forgotten on request. A sentence that sets a value of some work is none of this."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, Optional, Tuple

from . import i18n, inquiry, log, notes, settled
from .ontology import ASSUMPTION, Claim, State

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("facts")

PREFIX = "fact."
_TOLD = re.compile(r"^\s*(?:참고로|그리고|아|음|저기)?[\s,]*(?P<name>[^\d,.?!=:]{2,30}?)(?:은|는|이|가)\s+(?P<value>[^?？\n]{1,80}?)\s*(?:이야|야|입니다|이에요|예요|이다|이고|임|(?<=까지)|(?<=부터))(?:\s*기억해 ?(?:줘|둬|주세요))?\s*[.!]*\s*$")
_TOLD_EN = re.compile(r"^\s*(?:by the way|note that|fyi|remember(?: that)?|and|so)?[\s,]*(?!(?:how|what|when|where|which|who|whose|why|is|are|can|does|do|if|whether)\b)(?:the |our |my )?(?P<name>[a-z][a-z' -]{2,30}?) (?:is|are|will be) (?P<value>[^?\n]{1,80}?)\s*[.!]*\s*$", re.IGNORECASE)
_NO_NAME = re.compile(r"^(?:나|저|너|우리|이건?|그건?|저건?|이거|그거|저거|이것|그것|여기|거기|오늘|내일|어제|지금|문제|답|정답|결과|이번|다음|그게|이게|그럼|그런데|사실|아마|혹시|그 ?값|it|this|that|there|he|she|they|we|you|i|what|who|here|today|tomorrow|everything|nothing|which|how|why|when|where)$")
_NO_VALUE = re.compile(r"^(?:별로|그대로|좋|괜찮|안 ?돼|없|있|아니|맞|틀|뭐|어디|언제|누구|얼마|몇|not |fine|good|great|ok\b|okay|wrong|right|correct|what|too |very |so )")
_ASKS_KO = re.compile(r"^\W*(?P<name>.{2,40}?)(?:은|는|이|가|을|를)?\s*(?:뭐(?:야|였지|였어|지|예요|에요|라고 했지)?|무엇(?:이야|인가요|입니까)?|누구(?:야|지|였지|예요|인가요)?|어디(?:야|지|였지|예요|인가요)?|언제(?:야|지|였지|까지야|까지지|예요|인가요|까지인가요)?|얼마(?:야|였지|지)?|알려 ?(?:줘|주세요)|기억(?:나|해|하지)|말해 ?줘)\s*[?？.!]*\s*$")
_ASKS_EN = re.compile(r"^\W*(?:(?:what|who|when|where)(?:['’]?s| is| was| are)|tell me|do you remember) (?:the |our |my )?(?P<name>[a-z][a-z' -]{1,40}?)(?: again)?\s*[?.!]*\s*$")
_FORGET = re.compile(r"^\W*(?P<name>.{2,40}?)(?:은|는|을|를)?\s*(?:이제 )?(?:잊어|지워|삭제해) ?(?:줘|주세요|버려)?\W*$|^\W*forget (?:the |our |my )?(?P<en>[a-z][a-z' -]{1,40}?)\W*$")


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^(?:우리|저희|이번|the|our|my)\s+", "", name.lower().strip()))


def _find(state: State, name: str) -> Optional[Claim]:
    """The fact `name` calls: the whole name, or some words of it that only one fact has."""
    held, key = notes.kept(state, PREFIX), _key(name)
    for c in held:
        if _key(c.label) == key:
            return c
    words = [re.sub(r"(?:의|은|는|이|가)$", "", w) if not w.isascii() and len(w) > 2 else w for w in key.split()]
    near = [c for c in held if words and all(w in _key(c.label) for w in words)]
    return near[0] if len(near) == 1 else None


def told(text: str) -> Tuple[str, str]:
    """(name, value) of a sentence that states one, or ("", "")."""
    if len(text) > 160 or settled.CHANGE.search(text.lower()):
        return "", ""
    m = _TOLD.match(text) or (_TOLD_EN.match(text) if text.isascii() else None)
    if not m:
        return "", ""
    name, value = m.group("name").strip(), m.group("value").strip()
    if _NO_NAME.match(name.lower()) or _NO_VALUE.match(value.lower()) or len(name.split()) > 4:
        return "", ""
    return name, value


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    state, t = a.repo.read_state("main"), text.lower()
    say = inquiry._Words(a.lang)
    m = _FORGET.match(t)
    if m:
        c = _find(state, m.group("name") or m.group("en"))
        if c is not None:
            return notes.keep(a, text, n, "facts", say(f"{i18n.josa(c.label, '을/를')} 지웠습니다.", f"I no longer keep the {c.label}."), drop=[c.id])
    m = _ASKS_KO.match(t) or _ASKS_EN.match(t)
    if m:
        c = _find(state, m.group("name"))
        if c is not None:
            nth = say.nth(c.from_)
            return notes.tell(a, text, n, "fact", say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다({nth}).", f"The {c.label} is {c.value} (from {nth})."))
        return None
    name, value = told(text)
    if not name:
        return None
    if a.open_tasks() or any(s.name != "calendar" for s in settled.owners(a.skills, text)) or settled.corrections(text, a.skills, state):
        return None
    if any(s.settled and s.interpret(text, "probe", state, 0) and any(settled._at(w.lower(), t) for i in getattr(s, "inputs", ()) for w in s.names(i["id"]))
           for s in settled.jobs(a.skills, state)):
        return None  # it says a value of finished work
    old = _find(state, name)
    old = old if old is not None and _key(old.label) == _key(name) else None
    claim = Claim(old.id if old else f"{PREFIX}{n}", ASSUMPTION, value, label=old.label if old else name)
    unused = bool(re.search(r"\d", value) and settled.jobs(a.skills, state) and not re.search(r"월|일|시|am|pm|20\d\d", value))
    note = say(" 계산에는 넣지 않았습니다.", " It is not part of any calculation.") if unused else ""
    if old is not None:
        return notes.keep(a, text, n, "facts", say(f"{i18n.josa(old.label, '을/를')} {old.value}에서 {i18n.josa(value, '으로/로')} 고쳐 기억하겠습니다.", f"Noted: the {old.label} is {value} now, not {old.value}.") + note, [claim])
    return notes.keep(a, text, n, "facts", say(f"기억해 두겠습니다. {i18n.josa(name, '은/는')} {value}입니다.", f"I'll remember that the {name} is {value}.") + note, [claim])
