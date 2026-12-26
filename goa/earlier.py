"""Two pieces of the same kind of work, side by side: a second quote does not take the place of the first.

The last piece keeps its ids (`invoice.total`). When a new one starts, the one main holds is shelved: its claims are copied
to ids that name the request it was started by (`invoice.total@1`), dependencies included, so it stays on main as it was
and `renumbered` gives the skill that reads and corrects it. Conversations made before this have no shelf; an earlier piece
of theirs is read from the commits of main, and put on the shelf by its first correction. A trip the
user asks for beside another one ("대구 출장도 짜줘") has ids of its own on main (`trip.city@2`, see goa.trips).
Two trips asked for without such a word compete for one plan, and the user is asked which stands."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, links, log, settled
from .patterns import lazy
from .ontology import CONFIRMED, DECISION, PROGRESS, REQUEST, Claim, State
from .skills import Skill, TripSkill
from .specskill import SpecSkill

_log = log.get("earlier")

BESIDE = "beside:trip"   # the same mark of a trip asked for beside another that is still open; it is numbered when it is done
STARTS = "starts:"     # the `source_ref` of the Request claim that began a piece of work, with the name of its skill


def shelf_id(cid: str, n: int) -> str:
    """`invoice.total` -> `invoice.total@1`; the history of it (`invoice.total#req.2`) goes along."""
    head, mark, tail = cid.partition("#")
    return f"{head}@{n}{mark}{tail}"


def _own_ids(skill: Skill, state: State) -> List[str]:
    return [c.id for c in state if c.type not in (REQUEST, PROGRESS) and "@" not in c.id and not c.id.startswith("own.")
            and skill.names(c.id.partition("#")[0])]


def current(skill: Skill, state: State, repo: Any = None) -> int:
    """The request number the piece of `skill` on `state` was started by; 0 when it cannot be told."""
    nums = [_num(c.id) for c in state.of(REQUEST) if c.source_ref == STARTS + skill.name]
    if nums:
        return max(nums)
    pieces = inquiry._pieces(repo, skill) if repo is not None else []
    return _num(pieces[-1].request) if pieces else 0


def _num(req: str) -> int:
    tail = req.rpartition(".")[2]
    return int(tail) if tail.isdigit() else 0


def shelve(state: State, skill: Skill, n: int, keep: bool = True) -> List[str]:
    """Copy the piece of `skill` that `state` holds to the ids of request `n`; without `keep`, move it."""
    ids = _own_ids(skill, state)
    for cid in ids:
        if state.get(shelf_id(cid, n)) is None:
            c = state.get(cid).clone()
            c.id, c.depends_on = shelf_id(cid, n), [shelf_id(d, n) if skill.names(d) else d for d in c.depends_on]
            state.put(c)
        if not keep:
            del state.claims[cid]
    links.moved(state, ids, n)
    return ids


def unshelve(state: State, skill: Skill) -> None:
    """The last piece of `skill` on the shelf gets its own ids back: the piece that had them is gone."""
    on = shelved(state)
    ns = [n for i in [*getattr(skill, "inputs", ()), *skill.spec["claims"]] for n in on.get(i["id"], ())]  # type: ignore[attr-defined]
    if not ns:
        return
    n = max(ns)
    back = lambda cid: cid.replace(f"@{n}", "", 1) if re.search(rf"@{n}(?:#|$)", cid) and skill.names(cid.partition("@")[0]) else cid  # noqa: E731
    for cid in list(state.claims):
        c = state.claims[cid]
        c.depends_on = [back(d) for d in c.depends_on]
        c.source_ref = back(c.source_ref)
        if back(cid) != cid:
            del state.claims[cid]
            c.id = back(cid)
            state.put(c)


# --- the name of a piece ("A사 견적") ------------------------------------------------------------------------------------------
def name_id(n: int) -> str:
    return f"name.{n}"


def name_of(state: State, n: int) -> str:
    c = state.get(name_id(n)) if n else None
    return str(c.value) if c is not None else ""


_NO_NAME = lazy(r"^(?:새|새로운|신규|이번|다음|지난|최종|최신|간단|간단한|빠른|별도|추가|첫|이|그|저|우리|내|총|월|연|\d.*|.*(?:번째|으로|에서|에게|하고|해서|주는|보낼|위한|위해)|new|another|simple|quick|the|a|an|my|our|this|that|please|make|create|write|draft|prepare|first|second|final|next|last|me|for|updated?)$")


def name_in(text: str, skill: Skill) -> str:
    """Whose piece of work a message begins: "A사" of "A사 견적: 수량 10개"; "" when it names nobody."""
    for w in sorted(getattr(skill, "triggers", ()), key=len, reverse=True):
        m = w in text.lower() and re.match(rf"^\W*(?P<name>[^\s:：,.\d][^\s:：,.]{{0,20}}(?:\s[^\s:：,.]{{1,20}})?)(?:의|용)?\s+{re.escape(w)}(?:서|표)?(?:\s?(?:계산|작성))?\s*[:：]", text, re.IGNORECASE)
        if not m and w in text.lower() and w.isascii():
            m = re.match(rf"^\W*(?:(?:an?|the|new)\s)?{re.escape(w)}\s+for\s+(?P<name>[^\s:,.\d][^\s:,.]{{0,20}}(?:\s[^\s:,.]{{1,20}})?)\s*:", text, re.IGNORECASE)   # "Quote for Acme: 10 units"
        m = m or re.match(r"^\W*(?P<name>[^\s:：,.\d][^\s:：,.]{0,20})용(?:으로|도|의)?\s+(?=[^:：]*(?:똑같이|하나 ?더|복사|같은))", text)   # "B사용으로 똑같이 하나 더"
        if m:
            name = m.group("name").strip()
            own = " ".join([*getattr(skill, "_mention_words", ()), *(str(v).lower() for v in skill.spec["title"].values())]) if isinstance(skill.spec.get("title"), dict) else ""
            return "" if any(_NO_NAME.match(x.lower()) or x.lower() in own for x in name.split()) or skill.owns(name) else name
    return ""


def piece_number(job: "inquiry.Job") -> int:
    """The request that began the piece `job` is about."""
    at = job.skill.name.partition("@")[2]
    return int(at) if at.isdigit() else current(job.skill, job.state)


def titled(skill: Skill, main: State, n: int, order: int = 0) -> str:
    """What a piece is called: "A사 견적과 청구", "두 번째 견적과 청구"."""
    name, title = name_of(main, n), skill.title_on("", main)
    ko = skill.lang == "ko"
    return f"{name} {title}" if name else f"{i18n.ordinal(order, 'ko' if ko else 'en')} {title}" if order else title


def named_pieces(text: str, skills: Sequence[Skill], repo: Any, main: State, open_: Sequence[Tuple[int, str, State, str]] = ()) -> List[Tuple[Skill, int, Piece, Tuple[int, int]]]:
    """(skill, which one, the piece, where) for the pieces of work `text` calls by the name they were given."""
    names = [c for c in main if c.id.startswith("name.") and "#" not in c.id]
    names += [c for n, _, state, _ in open_ for c in [state.get(name_id(n))] if c is not None and main.get(c.id) is None]
    t, out = text.lower(), []
    hits = [(c, span) for c in names for span in [settled._at(str(c.value).lower(), t)] if span]
    if not hits:
        return []
    for skill in [s for s in skills if isinstance(s, SpecSkill) and "@" not in s.name]:
        nums = {_num(c.id) for c, _ in hits}
        began = {_num(c.id) for state in [main, *(s for _, _, s, _ in open_)] for c in state.of(REQUEST) if c.source_ref == STARTS + skill.name}
        if not nums & began:
            continue
        for i, p in enumerate(pieces(repo, skill, main, [(n, b, s) for n, b, s, name in open_ if name == skill.name]), 1):
            out += [(skill, i, p, span) for c, span in hits if _num(c.id) == p.n]
    return out


def shelved(state: State) -> Dict[str, List[int]]:
    """Name of a claim's first part -> the request numbers of the pieces on the shelf."""
    out: Dict[str, List[int]] = {}
    for cid in state.claims:
        if "@" in cid and "#" not in cid:
            head, _, n = cid.partition("@")
            if n.isdigit() and int(n) not in out.setdefault(head, []):
                out[head].append(int(n))
    return out


# --- the skill of an earlier piece ------------------------------------------------------------------------------------------
def _renamed(e: Any, ids: Iterable[str], n: int) -> Any:
    if isinstance(e, dict):
        return {k: shelf_id(v, n) if k in ("ref", "id") and v in ids else _renamed(v, ids, n) for k, v in e.items()}
    if isinstance(e, list):
        return [shelf_id(x, n) if isinstance(x, str) and x in ids else _renamed(x, ids, n) for x in e]
    return e


def renumbered(skill: SpecSkill, n: int, order: int = 0) -> SpecSkill:
    """`skill` for the piece request `n` began. `order` is which one it is, for its title."""
    if isinstance(skill, TripSkill):
        return skill.numbered(n)   # type: ignore[return-value]
    spec = skill.spec if not hasattr(skill, "base") else skill.base.spec
    ids = {i["id"] for i in spec["inputs"]} | {c["id"] for c in spec["claims"]}
    new = _renamed({"inputs": spec["inputs"], "claims": spec["claims"]}, ids, n)
    title = spec.get("title", spec["name"])
    title = title if isinstance(title, dict) else {"en": str(title), "ko": str(title)}
    if order:
        title = {k: f"{i18n.ordinal(order, k)} {v}" for k, v in title.items() if k in ("en", "ko")}
    out = SpecSkill({**spec, **new, "name": f"{spec['name']}@{n}", "title": title}, skill.lang, skill.source)
    out.peers = skill.peers  # type: ignore[method-assign]
    return out


def called(name: str, skills: Sequence[Skill]) -> Optional[Skill]:
    """The skill a `Skill` trailer names, one of an earlier piece ("invoice@1") included."""
    base, at, n = name.partition("@")
    skill = next((s for s in skills if s.name == base), None)
    return renumbered(skill, int(n)) if isinstance(skill, (SpecSkill, TripSkill)) and at and n.isdigit() else skill


# --- which piece a message means -------------------------------------------------------------------------------------------
class Pick(NamedTuple):
    job: "inquiry.Job"      # the piece meant; `ref` is main or its open branch
    order: int              # 1 for the first
    last: bool              # it is the one that keeps its ids
    text: str               # the message without the words that say which


class Piece(NamedTuple):
    n: int                  # the request that began it
    ref: str
    state: State            # where its values are read
    skill: Skill            # the skill that reads them there


_WHICH = lazy(rf"(?P<ko>{'|'.join(inquiry._ORDINAL_KO)}) ?번째|(?<![\d.])(?P<n>\d{{1,3}}) ?(?:번째|번(?![가-힣])|st\b|nd\b|rd\b|th\b)|(?P<start>맨 ?처음)"
                    rf"|\b(?:the )?(?P<en>{'|'.join(inquiry._ORDINAL_EN)})\b|(?P<before>이전|지난번?|저번|\b(?:the )?(?:previous|earlier)\b)"
                    r"|(?P<last>마지막|최근|\b(?:the )?(?:last|latest)\b)")


def pieces(repo: Any, skill: Skill, main: State, open_: Sequence[Tuple[int, str, State]] = ()) -> List[Piece]:
    """Every piece of `skill`'s work there is, in the order it was begun: on main, on its shelf, and open."""
    out: List[Piece] = []
    done = inquiry._pieces(repo, skill)
    for i, p in enumerate(done):
        n = _num(p.request)
        if i == len(done) - 1:
            out.append(Piece(n, "main", main, skill))
            continue
        if not isinstance(skill, SpecSkill):  # a trip has no shelf: another one takes its place, or competes with it
            out.append(Piece(n, "", main, skill))
            continue
        state = main
        if not any(c.endswith(f"@{n}") for c in main.claims):  # made before there was a shelf: read from history
            state = main.copy()
            for c in p.state:
                if c.type not in (REQUEST, PROGRESS) and "@" not in c.id and "#" not in c.id and skill.names(c.id):
                    c = c.clone()
                    c.id, c.depends_on = shelf_id(c.id, n), [shelf_id(d, n) if skill.names(d) else d for d in c.depends_on]
                    state.put(c)
        out.append(Piece(n, "main", state, renumbered(skill, n, i + 1)))
    have = {p.n for p in out}
    out += [Piece(n, branch, state, skill) for n, branch, state in open_ if n not in have]
    return sorted(out, key=lambda p: p.n)


def pick(text: str, skills: Sequence[Skill], repo: Any, main: State, open_: Sequence[Tuple[int, str, State, str]] = ()) -> Optional[Pick]:
    """The piece an ordinal right before the name of the work points at ("첫 번째 견적서의 수량"), or None."""
    t = text.lower()
    called = named_pieces(text, skills, repo, main, open_)
    own = {s.name for s in settled.owners(skills, text)}
    called = [x for x in called if not own or x[0].name in own]
    if called and len({x[2].n for x in called if str(name_of(x[2].state, x[2].n)).lower() == str(name_of(called[-1][2].state, called[-1][2].n)).lower()}) == len({x[2].n for x in called}) \
            and not re.match(r"[^:：\n]{1,40}[:：]\s*\S", text):
        skill, order, p, span = called[-1]  # two of one name: the later one
        left = re.sub(r"\s{2,}", " ", text[:span[0]] + " " + re.sub(r"^(?:의|은|는|이|가)(?=\s)", "", text[span[1]:])).strip()
        _log.info("%s number %d is called by its name", skill.name, order)
        return Pick(inquiry.Job(p.skill, p.state, p.ref), order, order == len(called), left)
    if not _WHICH.search(t):
        return None
    ours = settled.owners(skills, text)
    ours += [s for s in settled.jobs(skills, main) if s not in ours and _titled(s) and _titled(s) in t]   # "첫 번째 환불": a title no message begins work with
    for skill in ours:
        if not skill.settled or settled.another(text, skill):
            continue
        for m in _WHICH.finditer(t):
            near = t[m.end():m.end() + 30]
            if not re.match(r"(?:\s|의)*", near) or not _names_work(near, skill):
                continue
            all_ = pieces(repo, skill, main, [(n, b, s) for n, b, s, name in open_ if name == skill.name])
            g = m.groupdict()
            order = (inquiry._ORDINAL_KO.get(g["ko"] or "") or inquiry._ORDINAL_EN.get(re.sub(r"^the ", "", g["en"] or "")) or int(g["n"] or 0)
                     or (1 if g["start"] else len(all_) - 1 if g["before"] else len(all_)))
            left = re.sub(r"\s{2,}", " ", text[:m.start()] + " " + text[m.end():]).strip()
            if 1 <= order <= len(all_) and not all_[order - 1].ref:
                return Pick(inquiry.Job(skill, main, ""), order, False, "")
            if not 1 <= order <= len(all_):
                return Pick(inquiry.Job(skill, main, ""), order, False, str(len(all_)))
            p = all_[order - 1]
            _log.info("%s number %d is the one of req.%d (%s)", skill.name, order, p.n, p.ref)
            return Pick(inquiry.Job(p.skill, p.state, p.ref), order, order == len(all_), left)
    return None


def _titled(skill: Skill) -> str:
    return skill.kind_title.lower() if isinstance(skill, SpecSkill) else ""


def _names_work(near: str, skill: Skill) -> bool:
    """Whether `near` begins with a word for the work of `skill`."""
    near = near.lstrip()
    if _titled(skill) and re.match(re.escape(_titled(skill)) + r"(?:의|은|는|이|가|에서)?(?![가-힣a-z])", near):
        return True
    if any(near.startswith(w) for w in getattr(skill, "triggers", ())):
        return True
    word = re.match(r"\s*(?:의\s*)?([^\s,.?]+(?:\s+[^\s,.?]+)?)", near)
    return bool(word) and skill.owns(word.group(1)) and any(
        word.group(1).startswith(w) or f" {w}" in word.group(1) for w in getattr(skill, "triggers", ()) or [word.group(1)])


# --- sums over several pieces -----------------------------------------------------------------------------------------------
_ADD = lazy(r"더하|더해|합치|합쳐|합한|합산|총합|모두 ?합|다 ?합|합은|합이|\b(?:add(?:ed)?|sum|altogether|combined|together|in total)\b")
_LESS = lazy(r"차이|차액|얼마나 ?(?:더|덜)|\bdifference\b")
_ALL = lazy(r"(?:(?P<ko>두|세|네|다섯|여섯) ?(?:개|건|장|곳)?의?|(?P<en>two|three|four|five|six|both)|모든|전체|전부|모두|\ball\b)")
_COUNT = {"두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "both": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


# "두 견적 합계 더해줘", "add up the two quote totals": an order that changes nothing, and asks for the sum
SUM_UP = lazy(r"(?:더해|합쳐|합산해)(?:서)?\s?(?:줘|주세요|봐|줄래)[가-힣 ]{0,6}\W*$|^\W*(?:please |can you |could you |now )*(?:(?:add|sum|total) up|sum|add) (?!\d)[^\d]{0,60}(?:\btotals?|\bamounts?|\bquotes|\bboth|\btogether|\bthem)(?: up| together)?(?: please)?\W*$")


def total(text: str, skills: Sequence[Skill], repo: Any, main: State, open_: Sequence[Tuple[int, str, State, str]], lang: str) -> Optional[Tuple[str, str]]:
    """(answer, ref) to "두 견적서 합계를 더하면 얼마야?" and to the same over two kinds of work, or None."""
    t = text.lower()
    less = bool(_LESS.search(t))
    if not (_ADD.search(t) or less) or not (inquiry._asks(t) or SUM_UP.search(t)) or settled.CHANGE.search(re.sub(r"\badd\b", " ", t)) and not less:
        return None
    ko = i18n.template_lang(lang) == "ko"
    say = inquiry._Words(lang)
    own = [s for s in settled.owners(skills, text) if s.settled]
    rows: List[Tuple[str, Any]] = []
    if len(own) == 1 and (_ALL.search(t) or len(_WHICH.findall(t)) > 1):
        skill = own[0]
        all_ = pieces(repo, skill, main, [(n, b, s) for n, b, s, name in open_ if name == skill.name])
        orders = [inquiry._ORDINAL_KO.get(m["ko"] or "") or inquiry._ORDINAL_EN.get(re.sub(r"^the ", "", m["en"] or "")) or int(m["n"] or 0) for m in _WHICH.finditer(t)]
        chosen = [(o, all_[o - 1]) for o in orders if 1 <= o <= len(all_)] if len(orders) > 1 else list(enumerate(all_, 1))
        many = _ALL.search(t)
        want = 2 if _THE_TWO.match(t) else _COUNT.get((many.group("ko") or many.group("en") or "") if many else "")
        if want and len(orders) < 2:
            chosen = chosen[-want:]
        if len(chosen) < 2 or want and len(chosen) != want:
            title = skill.title_on("", main)
            return (f"{title} 작업이 {len(all_)}건뿐이라 더할 수 없습니다." if ko else f"There is only {len(all_)} of that work ({title}), so there is nothing to add up."), "main"
        for order, p in chosen:
            cid = _asked(_no_sum_words(t), p.skill, inquiry._finish(p.skill, p.state.copy()))
            c = inquiry._finish(p.skill, p.state.copy()).get(cid) if cid else None
            if c is None or c.status != CONFIRMED or not inquiry._number(c.value):
                names = ", ".join(dict.fromkeys(x.label for x in inquiry._finish(p.skill, p.state.copy())
                                                if x.id in p.skill.produces and inquiry._number(x.value)))
                return say(f"어느 값을 더할지 알 수 없습니다. {names} 가운데 하나를 말씀해 주세요.", f"I can't tell which value to add up. Name one of these: {names}."), "main"
            rows.append((f"{i18n.ordinal(order, 'ko' if ko else 'en')} {c.label}", c.value))
    elif len(own) > 1:
        held = {s.name for s in settled.jobs(skills, main)}
        for skill in own:
            if skill.name not in held:
                return None
            cid = _asked(_no_sum_words(t), skill, main)
            c = main.get(cid) if cid else None
            if c is None or c.status != CONFIRMED or not inquiry._number(c.value):
                return None
            rows.append((f"{skill.title_on('', main)} {c.label}", c.value))
    if len(rows) < 2:
        return None
    if less:
        out = abs(rows[0][1] - rows[1][1])
        body = ", ".join(f"{label} {i18n.number(v)}" for label, v in rows[:2])
        return (say(f"차이는 {i18n.number(out)}입니다. {body}.", f"The difference is {i18n.number(out)}: {body}.")), "main"
    body = " + ".join(f"{label} {i18n.number(v)}" for label, v in rows)
    out = sum(v for _, v in rows)
    return say(f"더하면 {i18n.number(out)}입니다. {body}.", f"Together that is {i18n.number(out)}: {body}."), "main"


_VERSUS = lazy(r"비교|차이|나란히|둘 ?중|중에?서? ?(?:뭐|뭘|무엇|어느|어떤|누가|더|제일|가장)|(?:뭐|무엇|어느|어떤|어디|누가)[가-힣 ]{0,6}(?:더|제일|가장) ?|\b(?:compar\w*|versus|vs|side by side|which(?: one)?|bigger|larger|cheaper|higher|lower|smaller)\b")
_WHICH_ONE = lazy(r"(?:더|제일|가장) ?(?P<up>크|커|큰|비싸|비싼|높|많|나가)|(?:더 ?|제일 ?|가장 ?|(?:뭐가|어느 ?게|어디가) ?)(?P<down>작|싸|싼|저렴|낮|적)|\b(?P<en>bigger|larger|higher|more expensive|biggest|largest|highest|most expensive)\b|\b(?P<en2>cheaper|smaller|lower|cheapest|smallest|lowest)\b")


_THE_TWO = lazy(r"^\W*(?:그럼\s*|그래서\s*)?(?:이\s*)?(?:둘|두 ?(?:개|건)|두 ?가지)(?:은|이|의|을|중에?)?\s*(?:서로\s*)?(?:금액\s*|총액\s*)?(?:차이|비교|얼마나)|^\W*(?:so )?(?:what(?:'s| is) )?the difference(?: between (?:the two|them|both))?\W*$|^\W*compare (?:the two|them|both)\b")


def compare(text: str, skills: Sequence[Skill], repo: Any, main: State, open_: Sequence[Tuple[int, str, State, str]], lang: str) -> Optional[Tuple[str, str]]:
    """(answer, ref) to "두 견적 비교해줘" and "견적 두 개 중에 뭐가 더 커?": pieces of one kind of work side by side."""
    t = text.lower()
    if not _VERSUS.search(t) or settled.CHANGE.search(t) or len(t) > 200:
        return None
    own = [s for s in settled.owners(skills, text) if isinstance(s, SpecSkill)]
    names = [c for c in main if c.id.startswith("name.") and "#" not in c.id]
    if not own and len(names) > 1 and _WHICH_ONE.search(t) and len(t) < 40:  # "어디가 더 싸?" of two quotes with a name
        began = {c.source_ref for x in names for c in [main.get(f"req.{_num(x.id)}")] if c is not None}
        own = [s for s in skills if STARTS + s.name in began and isinstance(s, SpecSkill)] if len(began) == 1 else []
    if not own and _THE_TWO.match(t):   # "둘 차이는?": the kind of work there are two pieces of
        own = [s for s in skills if isinstance(s, SpecSkill) and "@" not in s.name and not hasattr(s, "items") and len(pieces(repo, s, main)) > 1][:2]
    if len(own) != 1 or settled.another(text, own[0]) or not (_THE_TWO.match(t) or _ALL.search(t) or len(_WHICH.findall(t)) > 1 or re.search(r"견적들|끼리|둘 ?중", t) or _WHICH_ONE.search(t)):
        return None
    skill, say = own[0], inquiry._Words(lang)
    all_ = pieces(repo, skill, main, [(n, b, s) for n, b, s, name in open_ if name == skill.name])
    orders = [inquiry._ORDINAL_KO.get(m["ko"] or "") or inquiry._ORDINAL_EN.get(re.sub(r"^the ", "", m["en"] or "")) or int(m["n"] or 0) for m in _WHICH.finditer(t)]
    chosen = [(o, all_[o - 1]) for o in orders if 1 <= o <= len(all_)] if len(orders) > 1 else list(enumerate(all_, 1))
    many = _ALL.search(t)
    want = _COUNT.get((many.group("ko") or many.group("en") or "") if many else "")
    if want and len(orders) < 2:
        chosen = chosen[-want:]
    title = skill.title_on("", main)
    if len(chosen) < 2:
        if not all_ or not (_ALL.search(t) or len(orders) > 1):
            return None
        return say(f"{title} 작업이 {len(all_)}건뿐이라 비교할 수 없습니다.", f"There is only {len(all_)} of that work ({title}), so there is nothing to compare."), "main"
    chosen = chosen[-6:]
    rows, totals = [], []
    for order, p in chosen:
        state = inquiry._finish(p.skill, p.state.copy())
        cid = _asked(_VERSUS.sub(" ", t), p.skill, state)
        given = [say.named(p.skill, state, i["id"], state.get(i["id"]).value) for i in p.skill.inputs if state.get(i["id"]) is not None and state.get(i["id"]).value is not None]
        end = state.get(cid) if cid else None
        name = titled(skill, main, p.n, order)
        rows.append(f"- {name}: {', '.join(given[:6])}" + (f" → {end.label or cid} {i18n.number(end.value)}" if end is not None else ""))
        if end is not None and inquiry._number(end.value):
            totals.append((end.value, name, end.label or cid))
    lead = ""
    if len(totals) == len(chosen):
        m = _WHICH_ONE.search(t)
        down = bool(m and (m["down"] or m["en2"]))
        best = (min if down else max)(v for v, _, _ in totals)
        top = [name for v, name, _ in totals if v == best]
        other = (max if down else min)(v for v, _, _ in totals)
        label = totals[0][2]
        if best == other:
            lead = say(f"{i18n.josa(label, '이/가')} 모두 {i18n.number(best)}으로 같습니다.", f"They have the same {label}: {i18n.number(best)}.")
        else:
            gap = i18n.number(round(abs(best - other), 6))
            lead = say(f"{i18n.josa(', '.join(top), '이/가')} {label} 기준으로 더 {('쌉니다' if re.search('싸|싼|저렴', t) else '작습니다') if down else '큽니다'}. 차이는 {gap}입니다.",
                       f"By {label}, {i18n.join(top, 'en')} is {'lower' if down else 'higher'}. The difference is {gap}.")
    return "\n".join(filter(None, [lead, *rows])), "main"


def _no_sum_words(t: str) -> str:
    return re.sub(r"총합|합은|합이|합산|합한|합치|합쳐|모두 ?합|다 ?합|\bsum\b|in total", lambda m: " " * len(m.group()), t)


def _asked(t: str, skill: Skill, state: State) -> str:
    """The value of `skill` a sentence names, else what its work ends in."""
    title = skill.title_on("", state).lower()
    if "@" in skill.name:  # without "첫 번째" or "first"
        title = re.sub(r"^\S+ 번째 |^\S+ (?=[a-z])", "", title)
    for name in sorted({title, *getattr(skill, "triggers", ())}, key=len, reverse=True):
        t = t.replace(name, " " * len(name))  # "페인트 작업" is the work, not its "작업 일수"
    said = [s.cid for s in inquiry._spoken(t, skill, state) if inquiry._number(state.get(s.cid).value)]
    said = [c for c in said if c in skill.produces] or said
    if said:
        return said[0]
    ends = [cid for cid in skill.produces if not (cid.startswith("own.") and skill.name != "own") and state.get(cid) is not None and state.get(cid).type == DECISION and inquiry._number(state.get(cid).value)]
    return ends[-1] if ends else ""


def asked(t: str, job: "inquiry.Job") -> Optional[Tuple[str, Any]]:
    """(label, value) of what a question names in `job`, worked out from the conditions it has so far."""
    state = inquiry._finish(job.skill, job.state.copy())
    cid = _asked(t, job.skill, state)
    c = state.get(cid) if cid else None
    return (c.label, c.value) if c is not None and c.value is not None else None


def apart(starts: bool, corrects: bool, skill: Skill, base: State, main: State, branch: State, repo: Any) -> Tuple[State, State, State, Optional[int]]:
    """(base, main, branch) for the merge of a piece of work when main got another piece of that kind meanwhile: the two
    are kept side by side, never mixed value by value. The number is set when the branch corrects a piece that has gone to
    the shelf since: it is merged there."""
    if not isinstance(skill, SpecSkill) or "@" in skill.name or skill.name == "own":
        return base, main, branch, None
    was, now = current(skill, base), current(skill, main)
    if not now or now == was:
        return base, main, branch, None
    if starts:
        base, main = base.copy(), main.copy()
        for state, n in ((base, was), (main, now)):
            if n:
                shelve(state, skill, n, keep=False)
        for cid, c in list(main.claims.items()):  # shelved by the piece on main already: the same on every side
            if was and cid.partition("#")[0].endswith(f"@{was}"):
                for state in (base, branch):
                    if state.get(cid) is None:
                        state.put(c.clone())
        _log.info("%s of req.%d on main goes to the shelf: another one is merged", skill.name, now)
        return base, main, branch, None
    if corrects and was:
        base, branch = base.copy(), branch.copy()
        for state in (base, branch):
            shelve(state, skill, was, keep=False)
        _log.info("the correction of %s goes to the shelf with req.%d", skill.name, was)
        return base, main, branch, was
    return base, main, branch, None
