"""Taking finished work out of the conversation, and putting it back: "견적 삭제해줘", "급여 계산 지워줘", "Delete this quote".

A deletion is a commit of its own on a new `req/<n>`, merged like any request: main no longer holds the claims, and Git keeps
every value they had. What leaned on them (a list that took over the total, a formula) is marked invalid, so it is not told as
confirmed, and the answer names it.

Such a commit, and any other whose change is more than new values (a renamed item, a changed fact, a rule), carries the trailer
`Snap`. `undo` puts back exactly what that commit changed, provenance included, and `redo` takes that back again."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Set, Tuple

from . import earlier, i18n, inquiry, limits, links, lists, log, notes, settled
from .ontology import CONFIRMED, DECISION, FINDING, INVALID, PROGRESS, REQUEST, Claim, State
from .patterns import later, lazy
from .skills import CalendarSkill, TripSkill
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("removal")
trips = later("trips")

GONE = "deleted:"     # the `source_ref` of the Request claim that began deleted work
_DELETE = lazy(r"(?:삭제|제거|폐기)(?:를|을)?\s?(?:해|하자|부탁)[가-힣 ]*[.!~]*$|(?:지워|없애|비워|날려)(?:\s?(?:줘|주세요|버려|줄래|요|봐))*[.!~]*$|(?:지우|없애|비우)자[.!]*$|(?:삭제|제거|폐기)[.!]*$"
               r"|^\W*(?:please |can you |could you |now )*(?:delete|remove|discard|erase|clear|get rid of)\b")
_FILL = lazy(r"^(?:이|그|저|방금|아까|만든|만들었던|우리|이제|좀|다|모두|전부|전체|싹|작업|계산|업무|내용|결과|기록|것|거|건|이거|그거|이것|그것|이건|그건|현재|지금|(?:삭제|제거|폐기|지워|없애|비워|날려|지우|비우)\S*|해|해줘|줘|주세요|버려|부탁\S*|리스트|목록"
             r"|the|this|that|it|my|our|whole|entire|all|of|please|can|could|you|now|delete|remove|discard|erase|clear|get|rid|work|calculation|for|me|everything|list)(?:은|는|을|를|도|이|가|의)?$")
_ALL = lazy(r"(?<![가-힣])(?:모두|전부|전체|다|싹)(?![가-힣])|\b(?:all|everything)\b")
_THIS = lazy(r"(?<![가-힣])(?:이|그|방금)\s|이거|그거|이것|그것|이건|그건|작업|계산|\b(?:this|that|it)\b")


class Target(NamedTuple):
    skill: Any          # the skill that reads the piece
    base: Any           # the skill of that kind of work
    n: int              # the request that began it, 0 when it cannot be told
    title: str


def _pieces(a: "Agent", main: State) -> List[Target]:
    """Every piece of finished work main holds."""
    out: List[Target] = []
    for s in settled.jobs(a.skills, main) + [s for s in a.skills if isinstance(s, CalendarSkill) and any(c.id.startswith("meeting.") for c in main)]:
        if s.name == "own" or any(x.base.name == s.name for x in out):
            continue
        if isinstance(s, TripSkill):
            out += [Target(x.skill, x.skill, x.n, x.skill.title_on("", main)) for x in trips.trips(a) if x.task is None]
            continue
        if isinstance(s, lists.ListSkill) or not isinstance(s, SpecSkill):
            out.append(Target(s, s, 0, s.title_on("", main)))
            continue
        found = [p for p in earlier.pieces(a.repo, s, main) if p.ref == "main"]
        many = len(found) > 1
        for i, p in enumerate(found, 1):
            out.append(Target(p.skill, s, p.n, earlier.titled(s, main, p.n, i if many else 0)))
        if not found:
            out.append(Target(s, s, 0, s.title_on("", main)))
    return out


def _ids(t: Target, main: State) -> List[str]:
    """The live claims of one piece of work."""
    live = [c.id for c in main if c.type not in (REQUEST, PROGRESS) and "#" not in c.id]
    if isinstance(t.base, lists.ListSkill):
        return [cid for cid in live if cid.startswith(t.base.name + ".")]
    if isinstance(t.base, TripSkill):
        return [cid for cid in live if t.skill.names(cid)]   # its conditions too: no budget is left beside a trip that is gone
    if not isinstance(t.base, SpecSkill):
        return [cid for cid in live if cid.startswith("meeting.")]
    at = t.skill.name.partition("@")[2]
    own = [cid for cid in live if cid.partition("@")[2] == at and not cid.startswith("own.")
           and (t.base.names(cid.partition("@")[0]) or links.beside(cid) and t.base.names(links.beside(cid).partition("@")[0]))]
    return own + ([earlier.name_id(t.n)] if main.get(earlier.name_id(t.n)) is not None else [])


def _left(t: str, words: Set[str]) -> List[str]:
    """What `t` says besides `words` and the words every deletion has."""
    for w in sorted((w for w in words if w), key=len, reverse=True):
        t = re.sub(rf"(?<![a-z]){re.escape(w)}(?![a-z])" if w.isascii() else re.escape(w) + r"(?:서|표)?", " ", t)
    return [w for w in re.findall(r"[^\W_]+", t) if not _FILL.match(w) and not re.fullmatch(r"은|는|을|를|이|가|의|도|만|들", w)]


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    if len(t) > 100 or not _DELETE.search(t) or re.search(r"[?？]|\d ?(?:%|원|개)", t):
        return None
    main = a.repo.read_state("main")
    main_pieces = _pieces(a, main)
    for task in a.open_tasks():  # work still going on is stopped, not deleted
        if task.skill.settled and not task.corrects and task.skill.owns(t) and not _left(t, set(getattr(task.skill, "triggers", ()))):
            return a._apply("k4", 1.0, text, n, task)
    if not main_pieces:
        return None
    say = inquiry._Words(a.lang)
    order = None
    which = earlier.pick(text, a.skills, a.repo, main)
    if which is not None and which.job.ref:
        order, t = which.job.skill.name, which.text.lower()
    named, whole_ = [], []
    for p in main_pieces:
        words = {*getattr(p.base, "triggers", ()), *p.base.kind_title.lower().split()} if isinstance(p.base, SpecSkill) else {"출장", "여행", "일정", "trip", "plan"} if isinstance(p.base, TripSkill) else {"회의", "meeting"}
        words |= {p.base.kind_title.lower()} if isinstance(p.base, SpecSkill) else set()
        called = earlier.name_of(main, p.n)
        if _left(t, words | {called.lower()}):
            continue
        whole_.append(p)
        if any(settled._at(w, t) for w in words if w not in ("과", "와", "및", "and", "계산")) and (order is None or p.skill.name == order):
            named.append(p)
    called_ = [p for p in named if earlier.name_of(main, p.n) and settled._at(earlier.name_of(main, p.n).lower(), t)]
    picked = called_ or named or (whole_ if _THIS.search(t) or _ALL.search(t) or re.search(r"목록|리스트|\blist\b", t) else [])
    if re.search(r"목록|리스트|\blist\b", t) and not named:
        picked = [p for p in picked if isinstance(p.base, lists.ListSkill)]
    if not picked:
        return None
    if len(picked) > 1 and not _ALL.search(t):
        titles = [p.title for p in picked]
        _log.info("req.%d can delete several pieces: asked which", n)
        return notes.tell(a, text, n, "which", say(f"어느 것을 지울까요? {', '.join(titles)}. ‘{titles[0]} 삭제해줘’처럼 하나를 말씀해 주세요. 아직 지운 것은 없습니다.",
                                                   f"Which one? There is {i18n.join(titles, 'en')}. Say one, like “delete the {titles[0]}”. Nothing was deleted yet."))
    return _delete(a, text, n, main, picked, say)


def _delete(a: "Agent", text: str, n: int, main: State, picked: List[Target], say: "inquiry._Words") -> List["Answer"]:
    ids = list(dict.fromkeys(cid for p in picked for cid in _ids(p, main)))
    ids += [c.id for c, x in limits.kept(main) if x.target in ids]
    leans = [cid for cid in main.dependents(ids) if cid not in ids and "#" not in cid]
    gone = {p.base.name: p for p in picked}

    def rewrite(state: State) -> None:
        for cid in leans:
            if state.get(cid) is not None and state.get(cid).status == CONFIRMED:
                state.get(cid).status = INVALID
        for p in picked:
            c = state.get(f"req.{p.n}")
            if c is not None and c.source_ref.startswith(earlier.STARTS):
                c.source_ref = GONE + p.base.name
        for base, p in gone.items():  # the piece before it takes its place
            if isinstance(p.base, SpecSkill) and p.skill is p.base:
                earlier.unshelve(state, p.base)

    titles = [p.title for p in picked]
    said = say(f"{i18n.josa(', '.join(titles), '을/를')} 지웠습니다. 값은 기록에 남아 있어 ‘되돌려줘’라고 하면 돌아옵니다.",
               f"I deleted the {i18n.join([t[4:] if t.startswith('the ') else t for t in titles], 'en')}. The history keeps it: say “undo that” to bring it back.")
    rows = [c for c in (main.get(x) for x in leans) if c is not None and c.type in (FINDING, DECISION)]
    if rows:
        owners: Dict[str, List[str]] = {}
        for c in rows:
            s = next((s for s in a.skills if isinstance(s, SpecSkill) and c.id in s.work), None)
            owners.setdefault(s.kind_title if s is not None else "", []).append(c.label or c.id)
        names = ", ".join(f"{k} {', '.join(dict.fromkeys(v))}".strip() for k, v in owners.items())
        said += " " + say(f"{i18n.josa(names, '은/는')} 지운 값을 쓰고 있어서 이제 확정된 값이 아닙니다.", f"The {names} used a value that is gone, so it is not confirmed any more.")
    _log.info("req.%d deletes %s; %d claims leaned on them", n, [p.skill.name for p in picked], len(leans))
    return notes.keep(a, text, n, "deletion", said, drop=ids, rewrite=rewrite, snap=True)


def missing(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """A question about a value of work that was deleted, when no other work has a value of that name."""
    t = text.lower()
    if a._jobs() or not inquiry._asks(t) or len(t) > 80:
        return None
    gone = {c.source_ref[len(GONE):] for c in a.repo.read_state("main").of(REQUEST) if c.source_ref.startswith(GONE)}
    for s in a.skills:
        if s.name in gone and isinstance(s, SpecSkill) and any(settled._at(x.lower(), t) for cid in [*s._items, *s.work] for name in s.names(cid) for x in [name, *name.split()] if len(x) > 1):
            say = inquiry._Words(a.lang)
            return notes.tell(a, text, n, "deleted", say(f"{i18n.josa(s.kind_title, '은/는')} 지운 작업이라 지금 값이 없습니다. 다시 쓰려면 ‘되돌려줘’라고 보내 주세요.",
                                                         f"The {s.kind_title} was deleted, so it has no values now. Say “undo that” to bring it back."))
    return None


# --- putting it back ----------------------------------------------------------------------------------------------------------
def _latest(a: "Agent") -> Tuple[Optional[Tuple[str, Dict[str, str]]], Optional[Tuple[str, Dict[str, str]]]]:
    """(the newest snap commit on main that nothing took back, the newest commit that put one back when it is the last change)."""
    undone: Set[str] = set()
    snap = back = None
    later = False
    for sha, body in a.repo.log("main", n=inquiry.MAX_COMMITS):
        tr = inquiry.trailers(body)
        undone.update(x.strip() for x in tr.get("Undoes", "").split(",") if x.strip())
        if not body.startswith("Merge "):
            later = later or bool(tr.get("Corrects"))
            continue
        req = tr.get("Request", "")
        if tr.get("Snap") == "back" and back is None and not later and req not in undone:
            back = (sha, tr)
        if tr.get("Snap") == "yes" and req not in undone:
            snap = (sha, tr)
            break
        later = later or bool(tr.get("Snap"))
    return snap, back


def undo(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """Take back the newest snap commit, when nothing corrected a value after it. None: a correction is the newest."""
    if not inquiry.undo_asked(text):
        return None
    snap, _ = _latest(a)
    if snap is None:
        return None
    last = inquiry.last_correction(text, a.repo, [(t.branch, t.base, t.skill) for t in a.open_tasks()], a.skills)
    if last is not None and inquiry._num(last.request) > inquiry._num(snap[1]["Request"]):
        return None
    return _put_back(a, text, n, snap, "back")


def redo(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    _, back = _latest(a)
    return _put_back(a, text, n, back, "yes") if back is not None else None


def _put_back(a: "Agent", text: str, n: int, snap: Tuple[str, Dict[str, str]], mark: str) -> List["Answer"]:
    say = inquiry._Words(a.lang)
    sha, tr = snap
    after, before, main = a.repo.read_state(sha), a.repo.read_state(f"{sha}^"), a.repo.read_state("main")
    ids = [cid for cid in dict.fromkeys([*before.claims, *after.claims]) if cid != tr["Request"]
           and not _alike(before.get(cid), after.get(cid))]
    taken = [cid for cid in ids if after.get(cid) is None and main.get(cid) is not None and "#" not in cid]
    if taken:
        s = next((s for s in a.skills if isinstance(s, SpecSkill) and s.names(taken[0])), None)
        title = s.kind_title if s is not None else taken[0]
        return notes.tell(a, text, n, "undo", say(f"그 뒤에 {i18n.josa(title, '이/가')} 새로 생겨서 지운 것을 그 자리에 되돌릴 수 없습니다. 바꾼 것은 없습니다. 새 {title}을 먼저 지우면 되돌릴 수 있습니다.".replace("을 먼저", i18n.josa(title, '을/를')[len(title):] + " 먼저"),
                                                  f"There is a new {title} in its place since, so I can't bring the old one back. Nothing was changed. Delete the new one first."))
    put, lost = [], []

    def rewrite(state: State) -> None:
        for cid in ids:
            now, was = state.get(cid), before.get(cid)
            if not _alike(now, after.get(cid)):  # changed since: what is there now stays, worked out again when it is a result
                if now is not None and now.type in (FINDING, DECISION):
                    now.status = INVALID
                continue
            if was is None:
                state.claims.pop(cid, None)
                lost.append(cid)
            else:
                state.put(was.clone())
                put.append(cid)

    rewrite(main.copy())
    names = _named(a, [before.get(cid) or after.get(cid) for cid in ids], before)
    put.clear(), lost.clear()
    _log.info("req.%d puts back what %s changed: %d claims", n, tr["Request"], len(ids))
    return notes.keep(a, text, n, "restored" if mark == "back" else "deletion", say(
        f"{say.nth(tr['Request'])}에서 바꾼 것을 되돌렸습니다" + (f": {names}." if names else "."), f"I took back what {say.nth(tr['Request'])} changed" + (f": {names}." if names else ".")),
        rewrite=rewrite, snap=mark, undoes=tr["Request"])


def _alike(x: Optional[Claim], y: Optional[Claim]) -> bool:
    return x is None and y is None or x is not None and y is not None and x.to_dict() == y.to_dict()


def _named(a: "Agent", claims: List[Any], before: State) -> str:
    """A few of the values that are back, for the answer."""
    rows = [c for c in claims if c is not None and "#" not in c.id and c.type != REQUEST and before.get(c.id) is not None and c.value is not None]
    ends = [c for c in rows if c.type == DECISION and inquiry._number(c.value)] or [c for c in rows if inquiry._number(c.value) or len(str(c.value)) < 30]
    return ", ".join(f"{c.label or c.id} {i18n.number(c.value) if inquiry._number(c.value) else c.value}" for c in ends[-2:])


__all__ = ["GONE", "answer", "missing", "redo", "undo"]
