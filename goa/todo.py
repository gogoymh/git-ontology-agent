"""The to-do list of one conversation: "할 일: 보고서 쓰기, 메일 보내기", "보고서 쓰기는 끝냈어", "남은 할 일이 뭐야?".

Each item is one Assumption claim (`todo.<n>_<i>`) whose value is what to do; a finished one gets a Finding
(`todo.<n>_<i>.done`) that depends on it, so when it was done, and by which request, is in Git."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, List, Optional

from . import i18n, inquiry, lists as listed, log, notes, settled, unread
from .patterns import lazy
from .specskill import SpecSkill
from .ontology import ASSUMPTION, CONSTRAINT, FINDING, Claim, State

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("todo")

PREFIX = "todo."
ORDER = PREFIX + "order"      # the ids in the order to do them, once the user gave one
MAX_ITEMS = 50
_WORD = r"(?:할 ?일|투두|체크 ?리스트|준비물|챙길 ?(?:것|거)|check ?list|packing list|to-?do(?:s| list)?|tasks?)"
_ADD = lazy(rf"^\W*(?:(?:오늘|내일|이번 ?주|내|my|today['’]?s?)\s*)?(?:새 |추가 )?{_WORD}(?:\s*(?:목록|리스트|추가|list))?\s*[:：]\s*(?P<items>.+)$", re.IGNORECASE | re.DOTALL)
_ADD_TO = lazy(r"^\W*할 ?일(?: ?목록)?에\s*(?P<items>.+?)(?:을|를|도)?\s*(?:추가|넣어|더해|적어)\s?(?:해)?\s?(?:줘|주세요|둬)?\W*$|^\W*add (?P<en>.+?) to (?:my |the )?(?:to-?do(?: list)?|tasks?)\W*$", re.IGNORECASE)
_ADD_MORE = lazy(r"^\W*(?P<items>[^\d?？]{2,60}?)(?:을|를|도)?\s*(?:도 )?추가\s?(?:해)?\s?(?:줘|주세요|둬)\W*$|^\W*(?:please )?add (?P<en>[^\d?]{2,60}?)(?: too| please)?\W*$", re.IGNORECASE)
_LIST = lazy(r"^\W*(?:이제|아직|그럼)?\s*(?:뭐|뭘|무엇|무엇이|뭐가|몇 ?개)\s*(?:가\s*)?(?:더\s*)?(?:남았|남아|안 ?챙겼|빠졌|챙겨야)[가-힣 ]*\W*$|^\W*(?:지금|아직|오늘)?\s*(?:남은|안 ?끝난|못 ?한|해야 ?할|안 ?챙긴|전체|모든|내)?\s*(?:할 ?일|투두|체크 ?리스트|준비물)(?: ?목록| ?리스트)?(?:은|는|이|가|을|를)?\s*(?:좀 )?(?:뭐|무엇|뭔|몇|있|남|알려|보여|정리|말해)?[^\d:]{0,14}[?？.!]*\s*$"
                   r"|^\W*what(?: is|['’]s) (?:still )?left(?: to (?:pack|do))?\W*$|^\W*(?:what['’]?s|what is|what are|show(?: me)?|list)\b.*\b(?:to-?dos?(?: list)?|tasks?|left to do)\W*(?:left|remaining|now)?\W*$", re.IGNORECASE)
_DONE = lazy(r"^\W*(?P<name>.+?)(?:은|는|을|를|도|이|가)?\s*(?:다\s*)?(?:끝냈|끝났|완료|했어|했다|했나|했니|했습니다|마쳤|다 ?썼|처리했|보냈|챙겼|챙김|넣었|샀)(?:어|다|습니다|음|했어|했습니다|로 표시해 ?줘|처리해 ?줘|해)?(?:요)?\W*$"
                   r"|^\W*(?:i (?:have )?)?(?:finished|completed|did|done with|packed|bought)\s+(?P<en>.+?)\W*$|^\W*(?P<en2>.+?) (?:is|are) (?:done|finished|complete|packed)\W*$", re.IGNORECASE)
# what stands beside "했어" and says the thing is not done, or by whom it will be
_NOT_DONE = lazy(r"아직|못\s?(?:했|끝|보|썼|챙|샀)|안\s?(?:했|끝|보냈|썼|챙|샀)|거의|반(?:쯤|만|은|\s?정도)|절반|조금|일부|하다\s?말|기로\s?(?:했|됐)|려고\s?했|뻔\s?했|줄\s?알|[?？]|\d\s?(?:%|퍼센트|프로)|시작(?:은|만|을)?\s?했|(?:했|끝났|썼|보냈|샀|챙겼|마쳤)(?:나|니|던가|을까|는지|냐)|\b(?:not|almost|nearly|half|partly|barely|did i|n['’]t)\b", re.IGNORECASE)
_NTH = lazy(r"^(\d+)\s?(?:번|번째)(?: ?할 ?일)?$")
_REOPEN = lazy(r"^\W*(?P<name>.+?)(?:은|는|을|를)?\s*(?:아직 ?(?:안 ?끝|못 ?끝|안 ?했)|완료 ?취소|다시 ?(?:열어|해야))[가-힣 ]*\W*$")
_DROP = lazy(r"^\W*(?:할 ?일(?: ?목록)?에서\s*)?(?P<name>.+?)(?:은|는|을|를)?\s*(?:빼|지워|삭제해|없애)\s?(?:줘|주세요)\W*$")


_FIRST = lazy(r"^\W*(?P<name>.{2,40}?)(?:을|를|은|는)?\s*(?:(?:제일|가장|맨)\s*(?:먼저|처음(?:에|으로)?|위로|앞(?:으로|에)|우선(?:으로)?)|최우선(?:으로)?|(?<=[가-힣])부터)\s*(?:하게\s?|하도록\s?|둬\s?|옮겨\s?|올려\s?|처리\s?|놓아?\s?)?(?:해|하자|할래|할게|하고 ?싶어)?\s?(?:줘|주세요|둬)?(?:요)?\W*$"
               r"|^\W*(?:please )?(?:do|put|move|start with) (?:the )?(?P<en>.{2,40}?) (?:first|to the top|at the top|on top|before (?:the|all) (?:others|rest))\W*$", re.IGNORECASE)
_NEXT = lazy(r"^\W*(?:그럼|이제|자)?\s*(?:다음(?:에는?|엔|으로|은)?|그다음(?:에는?|엔)?|이제)\s*(?:뭐|뭘|무엇을?|무슨 ?일을?|어떤 ?일을?)\s*(?:부터\s*)?(?:하면|할까|해야|하지|해|하는 ?게|야|예요|인가요)[가-힣 ]*\W*$|^\W*(?:뭐|뭘|무엇)부터 (?:하면|할까|해야|하지|해)[가-힣 ]*\W*$"
              r"|^\W*(?:so )?what(?:['’]?s| is| should i do| do i do| comes) next(?: on (?:the|my) list)?\W*$", re.IGNORECASE)
_DUE = lazy(r"^\W*(?P<name>.{2,40}?)(?:은|는|을|를|의)?\s*(?:마감일?은 |기한은 )?(?P<day>\d{4}-\d{2}-\d{2})(?:\s?(?:까지|이|로|으로|에))?\s*(?:까지)?\s*(?:야|이야|예요|이에요|입니다|해야 ?(?:해|돼|합니다)|끝내야 ?(?:해|돼|합니다)|마감|마감이야|(?:마감일?|기한)(?:으로|로)?\s?(?:잡아|정해|바꿔|해)\s?(?:줘|주세요)|바꿔 ?(?:줘|주세요))?\W*$"
             r"|^\W*(?P<en>.{2,40}?) (?:is |must be done |has to be done )?(?:due|by|due on|due by)(?: on)? (?P<day_en>\d{4}-\d{2}-\d{2})\W*$", re.IGNORECASE)
_SORTED = lazy(r"부터\s*(?:순서대로\s*)?(?:보여|알려|정리|나열|적어)|순(?:으로|서대로)|\bby (?:due date|urgency)\b|\bmost urgent first\b")
_URGENT = lazy(r"(?:제일|가장|먼저|더)\s*(?:급|먼저|빨리|우선|시급)|(?:급한|시급한) ?(?:일|거|것|건)|(?:뭐|무엇|어떤)[가-힣 ]{0,8}(?:먼저|급)|\bmost urgent\b|\bwhat (?:should i do|is due|comes) (?:first|next)\b|\bdue (?:first|next)\b")


def _items(state: State) -> List[Claim]:
    rows = [c for c in notes.kept(state, PREFIX) if c.id != ORDER and not c.id.endswith((".done", ".due"))]
    order = state.get(ORDER)
    if order is None:
        return rows
    spots = {cid: k for k, cid in enumerate(str(order.value).split(", "))}
    return sorted(rows, key=lambda c: spots.get(c.id, len(spots)))


def _ordered(a: "Agent", text: str, n: int, state: State, items: List[Claim], say: "inquiry._Words") -> Optional[List["Answer"]]:
    """What to do next, and which item to do before the others: "회의 준비를 제일 먼저 하게 해줘", "다음에 뭐 하면 돼?"."""
    left = [c for c in items if _done(state, c) is None]
    if _NEXT.match(text) and not any(_due(state, c) for c in left):
        if not left:
            return notes.tell(a, text, n, "todo", _listed(state, say))
        rest = ", ".join(str(c.value) for c in left[1:])
        return notes.tell(a, text, n, "todo", say(f"다음 할 일은 ‘{left[0].value}’입니다." + (f" 그다음은 {rest}입니다." if rest else ""), f"Next is “{left[0].value}”." + (f" After that: {rest}." if rest else "")))
    m = _FIRST.match(text)
    hits = _find(state, next(g for g in m.groups() if g)) if m else []
    if len(hits) != 1:
        return None
    rows = [hits[0], *(c for c in items if c.id != hits[0].id)]
    made = Claim(ORDER, CONSTRAINT, ", ".join(c.id for c in rows), label=say("할 일 순서", "order of the to-dos"))
    notes.put(state, [made.clone()])
    return notes.keep(a, text, n, "to-dos", say(f"‘{hits[0].value}’ 일을 맨 앞에 두었습니다. ", f"“{hits[0].value}” comes first now. ") + _listed(state, say), [made], snap=True)


def _apart(said: str) -> str:
    """"1. 세금 신고 2. 메일" with each on a line of its own, without its number."""
    if re.match(r"\s*1[.)]\s*\D", said) and re.search(r"\s2[.)]\s*\D", said):
        return re.sub(r"\s+(?=\S)", " ", re.sub(r"(?:^|\s)\s*\d{1,2}[.)]\s*(?=\D)", "\x00", said)).replace("\x00", "\n").strip()
    return said


def lists(text: str) -> bool:
    """Whether `text` is nothing but a heading and several things to do, each a few words: not one task told in full."""
    m = _ADD.match(text)
    parts = [x.strip() for x in re.split(r"[,;\n]", _apart(m.group("items")))] if m and len(text) <= 400 else []
    return 2 <= len(parts) <= MAX_ITEMS and all(0 < len(x) <= 30 and not re.search(r"[?？:/]|\.\w|(?:줘|주세요|하라|할 ?것)[.!]*$", x) for x in parts)


def about(a: "Agent", text: str) -> bool:
    """Whether `text` is about the to-dos this conversation keeps, which GOA wrote down and no model has seen."""
    state = a.repo.read_state("main")
    items = _items(state) if len(text) <= 120 else []
    if not items:
        return False
    if _LIST.match(text) or _NEXT.match(text) or _URGENT.search(text.lower()) and len(text) < 60 and inquiry._asks(text.lower()):
        return True
    named = (m.group("name") or m.group("en") for m in (p.match(x) for p, x in ((_FIRST, text), (_DUE, _dated(text)))) if m)
    if any(len(_find(state, x)) == 1 for x in named if x):
        return True
    said = (next(g for g in m.groups() if g) for m in (p.match(text) for p in (_REOPEN, _DROP, _DONE)) if m)
    return any(str(c.value).lower() in x.lower() or x.lower() in str(c.value).lower() for x in said if len(x) > 1 for c in items)


def _done(state: State, c: Claim) -> Optional[Claim]:
    got = state.get(c.id + ".done")
    return got if got is not None and got.status == "confirmed" else None


def _due(state: State, c: Claim) -> str:
    got = state.get(c.id + ".due")
    return str(got.value) if got is not None and got.status == "confirmed" else ""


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


def _spoken_of(state: State, c: Claim) -> List[str]:
    """What the item `c` may be called: its words, each verb of it by its stem ("보고서 쓰기": "썼", "답장하기": "답장")."""
    words = str(c.value).lower().split()
    return [str(c.value).lower(), *words, *(re.sub(r"(?:하기|하고|보내기|쓰기|사기|기|ing|s)$", "", w) for w in words), *(w[:2] for w in words if len(w) > 2)]


def _listed(state: State, say: "inquiry._Words", every: bool = False) -> str:
    items = _items(state)
    left = [c for c in items if _done(state, c) is None]
    done = [c for c in items if _done(state, c) is not None]
    out = [say(f"남은 할 일은 {len(left)}개입니다.", f"{len(left)} to do.") if left else say("남은 할 일이 없습니다.", "Nothing is left to do.")]
    out += [f"{items.index(c) + 1}. {c.value}" + (say(f" ({_due(state, c)}까지)", f" (due {_due(state, c)})") if _due(state, c) else "") for c in left]
    if done and every:
        out.append(say("끝낸 일: ", "Done: ") + ", ".join(str(c.value) for c in done))
    return "\n".join(out)


_BY_DAY = lazy(r"(?<![가-힣])(?P<d>[월화수목금토일])요일(?=\s?까지)|(?<=\bby )(?P<en>mon|tues|wednes|thurs|fri|satur|sun)day\b", re.IGNORECASE)


def _dated(text: str, today: Optional[datetime.date] = None) -> str:
    """`text` with its days as dates; "금요일까지" is the next Friday there is, today counting."""
    today = today or datetime.date.today()

    def day(m: "re.Match[str]") -> str:
        k = "월화수목금토일".index(m.group("d")) if m.group("d") else ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun").index(m.group("en").lower())
        return (today + datetime.timedelta((k - today.weekday()) % 7)).isoformat()
    return _BY_DAY.sub(day, listed.dates(text))


def _deadlines(a: "Agent", text: str, n: int, state: State, items: List[Claim], say: "inquiry._Words") -> Optional[List["Answer"]]:
    """When an item has to be done ("보고서 쓰기는 3월 2일까지야"), and which one comes first."""
    left = [c for c in items if _done(state, c) is None]
    if _URGENT.search(text.lower()) and len(text) < 60 and inquiry._asks(text.lower()):
        rows = sorted((_due(state, c), str(c.value)) for c in left if _due(state, c))
        if rows and _SORTED.search(text.lower()):   # "급한 거부터 보여줘"
            rest = [str(c.value) for c in left if not _due(state, c)]
            lines = [f"{k}. {name}" + say(f" ({day}까지)", f" (due {day})") for k, (day, name) in enumerate(rows, 1)] + [f"{k}. {name}" for k, name in enumerate(rest, len(rows) + 1)]
            return notes.tell(a, text, n, "todo", say("마감이 가까운 일부터 보여 드립니다.\n", "The nearest due date first.\n") + "\n".join(lines))
        if not rows:
            return notes.tell(a, text, n, "todo", say("마감일을 정한 할 일이 없습니다. ‘보고서 쓰기는 3월 2일까지야’처럼 알려 주세요.", "No item has a due date yet. Say one like “write the report is due 2027-03-02”."))
        first = [name for day, name in rows if day == rows[0][0]]
        days = (datetime.date.fromisoformat(rows[0][0]) - datetime.date.today()).days
        when = say(f"{days}일 남음" if days > 0 else "오늘" if days == 0 else f"{-days}일 지남", f"{days} days left" if days > 0 else "today" if days == 0 else f"{-days} days late")
        return notes.tell(a, text, n, "todo", say(f"가장 급한 일은 {', '.join(first)}입니다. 마감은 {rows[0][0]}({when})입니다.", f"The most urgent is {', '.join(first)}, due {rows[0][0]} ({when})."))
    m = _DUE.match(_dated(text))
    hits = _find(state, m.group("name") or m.group("en")) if m else []
    if m is None or len(hits) != 1:
        return None
    c, day = hits[0], m.group("day") or m.group("day_en")
    try:
        datetime.date.fromisoformat(day)
    except ValueError:
        return None
    made = Claim(c.id + ".due", CONSTRAINT, day, depends_on=[c.id], label=say("마감일", "due"))
    state.put(made)
    return notes.keep(a, text, n, "to-dos", say(f"‘{c.value}’ 마감일을 {i18n.josa(day, '으로/로')} 적어 두었습니다. ", f"“{c.value}” is due {day}. ") + _listed(state, say), [made], snap=True)


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    say = inquiry._Words(a.lang)
    state = a.repo.read_state("main")
    m = _ADD.match(text) or _ADD_TO.match(text)
    if not m and _items(state) and (not a.open_tasks() or a.offline and all(type(t.skill) is SpecSkill for t in a.open_tasks())) and not settled.owners(a.skills, text) and not settled.corrections(text, a.skills, state):
        m = _ADD_MORE.match(text)
    if m and not re.search(r"[?？]\s*$", text):
        g = m.groupdict()
        said = g["items"] or g.get("en") or ""
        said = _apart(said)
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
    got = _ordered(a, text, n, state, items, say) or _deadlines(a, text, n, state, items, say)
    if got is not None:
        return got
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
        if kind == "done" and _NOT_DONE.search(text):
            return notes.tell(a, text, n, "todo", say(f"‘{c.value}’ 일은 아직 남은 것으로 두었습니다. ", f"“{c.value}” stays on the list. ") + _listed(state, say))
        if kind == "drop":
            drop = [c.id] + ([mark.id] if mark else []) + ([c.id + ".due"] if _due(state, c) else [])
            notes.put(state, (), drop)
            return notes.keep(a, text, n, "to-dos", say(f"‘{c.value}’ 항목을 뺐습니다. ", f"Took “{c.value}” off the list. ") + _listed(state, say), drop=drop, snap=True)
        if kind == "reopen":
            if mark is None:
                return notes.tell(a, text, n, "todo", _listed(state, say))
            notes.put(state, (), [mark.id])
            return notes.keep(a, text, n, "to-dos", _listed(state, say), drop=[mark.id])
        if mark is not None:
            return notes.tell(a, text, n, "todo", say(f"‘{c.value}’ 일은 이미 끝낸 것으로 되어 있습니다. ", f"“{c.value}” is done already. ") + _listed(state, say))
        strange = [] if getattr(a._now, "all_read", False) else unread.left(text, _spoken_of(state, c))
        if strange:
            return unread.hold(a, text, n, strange, say(f"‘{c.value}’ 일을 끝냈다면", f"If “{c.value}” is done,"), say(f"{c.value} 끝냈어", f"finished {c.value}"))
        made = Claim(c.id + ".done", FINDING, True, depends_on=[c.id], label=say("완료", "done"))
        state.put(made)
        return notes.keep(a, text, n, "to-dos", say(f"‘{c.value}’ 일을 끝낸 것으로 표시했습니다. ", f"Marked “{c.value}” as done. ") + _listed(state, say), [made])
    return None

