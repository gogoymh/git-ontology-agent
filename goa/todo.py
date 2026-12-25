"""The to-do list of one conversation: "할 일: 보고서 쓰기, 메일 보내기", "보고서 쓰기는 끝냈어", "남은 할 일이 뭐야?".

Each item is one Assumption claim (`todo.<n>_<i>`) whose value is what to do; a finished one gets a Finding
(`todo.<n>_<i>.done`) that depends on it, so when it was done, and by which request, is in Git."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, Optional

from . import inquiry, log, notes, settled
from .ontology import ASSUMPTION, FINDING, Claim, State

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("todo")

PREFIX = "todo."
MAX_ITEMS = 50
_WORD = r"(?:할 ?일|투두|to-?do(?:s| list)?|tasks?)"
_ADD = re.compile(rf"^\W*(?:(?:오늘|내일|이번 ?주|내|my|today['’]?s?)\s*)?(?:새 |추가 )?{_WORD}(?:\s*(?:목록|리스트|추가|list))?\s*[:：]\s*(?P<items>.+)$", re.IGNORECASE | re.DOTALL)
_ADD_TO = re.compile(r"^\W*할 ?일(?: ?목록)?에\s*(?P<items>.+?)(?:을|를|도)?\s*(?:추가|넣어|더해|적어)\s?(?:해)?\s?(?:줘|주세요|둬)?\W*$|^\W*add (?P<en>.+?) to (?:my |the )?(?:to-?do(?: list)?|tasks?)\W*$", re.IGNORECASE)
_ADD_MORE = re.compile(r"^\W*(?P<items>[^\d?？]{2,60}?)(?:을|를|도)?\s*(?:도 )?추가\s?(?:해)?\s?(?:줘|주세요|둬)\W*$|^\W*(?:please )?add (?P<en>[^\d?]{2,60}?)(?: too| please)?\W*$", re.IGNORECASE)
_LIST = re.compile(r"^\W*(?:지금|아직|오늘)?\s*(?:남은|안 ?끝난|못 ?한|해야 ?할|전체|모든|내)?\s*(?:할 ?일|투두)(?: ?목록| ?리스트)?(?:은|는|이|가|을|를)?\s*(?:좀 )?(?:뭐|무엇|뭔|몇|있|남|알려|보여|정리|말해)?[^\d:]{0,14}[?？.!]*\s*$"
                   r"|^\W*(?:what['’]?s|what is|what are|show(?: me)?|list)\b.*\b(?:to-?dos?(?: list)?|tasks?|left to do)\W*(?:left|remaining|now)?\W*$", re.IGNORECASE)
_DONE = re.compile(r"^\W*(?P<name>.+?)(?:은|는|을|를|도|이|가)?\s*(?:다\s*)?(?:끝냈|끝났|완료|했어|했다|했습니다|마쳤|다 ?썼|처리했|보냈)(?:어|다|습니다|음|했어|했습니다|로 표시해 ?줘|처리해 ?줘|해)?(?:요)?\W*$"
                   r"|^\W*(?:i (?:have )?)?(?:finished|completed|did|done with)\s+(?P<en>.+?)\W*$|^\W*(?P<en2>.+?) (?:is|are) (?:done|finished|complete)\W*$", re.IGNORECASE)
_NTH = re.compile(r"^(\d+)\s?(?:번|번째)(?: ?할 ?일)?$")
_REOPEN = re.compile(r"^\W*(?P<name>.+?)(?:은|는|을|를)?\s*(?:아직 ?(?:안 ?끝|못 ?끝|안 ?했)|완료 ?취소|다시 ?(?:열어|해야))[가-힣 ]*\W*$")
_DROP = re.compile(r"^\W*(?:할 ?일(?: ?목록)?에서\s*)?(?P<name>.+?)(?:은|는|을|를)?\s*(?:빼|지워|삭제해|없애)\s?(?:줘|주세요)\W*$")


def _items(state: State) -> List[Claim]:
    return [c for c in notes.kept(state, PREFIX) if not c.id.endswith(".done")]


def _done(state: State, c: Claim) -> Optional[Claim]:
    got = state.get(c.id + ".done")
    return got if got is not None and got.status == "confirmed" else None


def _find(state: State, said: str) -> List[Claim]:
    items, key = _items(state), re.sub(r"\s+", "", said.lower())
    m = _NTH.match(said.strip())
    if m:
        return items[int(m.group(1)) - 1:int(m.group(1))] if int(m.group(1)) else []
    names = [(re.sub(r"\s+", "", str(c.value).lower()), c) for c in items]
    exact = [c for name, c in names if name == key]
    near = [c for name, c in names if key in name or name in key]
    if not exact and not near and len(key) > 2:  # "보고서" + "다 썼어" for "보고서 쓰기"
        first = re.sub(r"(?:은|는|을|를|도)$", "", said.lower().split()[0])
        near = [c for name, c in names if len(first) > 1 and name.startswith(first)]
    return exact or near


def _listed(state: State, say: "inquiry._Words", every: bool = False) -> str:
    items = _items(state)
    left = [c for c in items if _done(state, c) is None]
    done = [c for c in items if _done(state, c) is not None]
    out = [say(f"남은 할 일은 {len(left)}개입니다.", f"{len(left)} to do.") if left else say("남은 할 일이 없습니다.", "Nothing is left to do.")]
    out += [f"{items.index(c) + 1}. {c.value}" for c in left]
    if done and every:
        out.append(say("끝낸 일: ", "Done: ") + ", ".join(str(c.value) for c in done))
    return "\n".join(out)


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    say = inquiry._Words(a.lang)
    state = a.repo.read_state("main")
    m = _ADD.match(text) or _ADD_TO.match(text)
    if not m and _items(state) and not a.open_tasks() and not settled.owners(a.skills, text) and not settled.corrections(text, a.skills, state):
        m = _ADD_MORE.match(text)
    if m and not re.search(r"[?？]\s*$", text):
        g = m.groupdict()
        said = g["items"] or g.get("en") or ""
        names = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", x).strip(" .") for x in re.split(r"[,;\n·]|\s그리고\s", said)]
        have = {str(c.value).lower() for c in _items(state) if _done(state, c) is None}
        names = [x for x in dict.fromkeys(names) if x and x.lower() not in have]
        room = MAX_ITEMS - len(_items(state))
        if not names:
            return notes.tell(a, text, n, "todo", say("이미 있는 할 일입니다.\n", "Those are on the list already.\n") + _listed(state, say))
        if len(names) > room:
            return notes.tell(a, text, n, "todo", say(f"할 일은 {MAX_ITEMS}개까지 적을 수 있는데 {len(_items(state)) + len(names)}개가 되어 추가하지 않았습니다.", f"A list holds {MAX_ITEMS} items at most, and this would make {len(_items(state)) + len(names)}, so I added none."))
        claims = [Claim(f"{PREFIX}{n}_{i}", ASSUMPTION, x, label=say("할 일", "to do")) for i, x in enumerate(names, 1)]
        for c in claims:
            state.put(c)
        return notes.keep(a, text, n, "to-dos", say(f"할 일 {len(names)}개를 적어 두었습니다. ", f"Added {len(names)}. ") + _listed(state, say), claims)
    items = _items(state)
    if _LIST.match(text) and (items or re.search(r"할 ?일|투두|to-?do", text, re.IGNORECASE) and not re.search(r"수 ?있", text)):
        return notes.tell(a, text, n, "todo", _listed(state, say, re.search(r"전체|모든|목록|리스트|list|all", text, re.IGNORECASE) is not None) if items else say("적어 둔 할 일이 없습니다. ‘할 일: 보고서 쓰기, 메일 보내기’처럼 알려 주세요.", "The to-do list is empty. Add to it with “To do: write the report, send the mail”."))
    if not items or len(text) > 120:
        return None
    for kind, pat in (("reopen", _REOPEN), ("drop", _DROP), ("done", _DONE)):
        m = pat.match(text)
        if not m:
            continue
        hits = _find(state, next(g for g in m.groups() if g))
        if not hits:
            continue
        if len(hits) > 1:
            return notes.tell(a, text, n, "todo", say(f"할 일이 여럿입니다: {', '.join(str(c.value) for c in hits)}. 하나를 말씀해 주세요.", f"Several match: {', '.join(str(c.value) for c in hits)}. Which one?"))
        c, mark = hits[0], _done(state, hits[0])
        if kind == "drop":
            drop = [c.id] + ([mark.id] if mark else [])
            notes.put(state, (), drop)
            return notes.keep(a, text, n, "to-dos", say(f"‘{c.value}’ 항목을 뺐습니다. ", f"Took “{c.value}” off the list. ") + _listed(state, say), drop=drop)
        if kind == "reopen":
            if mark is None:
                return notes.tell(a, text, n, "todo", _listed(state, say))
            notes.put(state, (), [mark.id])
            return notes.keep(a, text, n, "to-dos", _listed(state, say), drop=[mark.id])
        if mark is not None:
            return notes.tell(a, text, n, "todo", say(f"‘{c.value}’ 일은 이미 끝낸 것으로 되어 있습니다. ", f"“{c.value}” is done already. ") + _listed(state, say))
        made = Claim(c.id + ".done", FINDING, True, depends_on=[c.id], label=say("완료", "done"))
        state.put(made)
        return notes.keep(a, text, n, "to-dos", say(f"‘{c.value}’ 일을 끝낸 것으로 표시했습니다. ", f"Marked “{c.value}” as done. ") + _listed(state, say), [made])
    return None

