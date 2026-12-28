"""Two results at once: "견적 합계랑 실수령액 차이는?", "how much less is it with a 20% discount than with 10%?", and a part of an
amount put aside every month: "월급의 10% 저축하면 1년에 얼마야?".

Each is worked out from stored values and is itself never stored."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, NamedTuple, Optional, Sequence, Tuple

from . import earlier, i18n, inquiry, log, links, measure, notes, several, settled, trips, workunits
from .lists import ListSkill
from .ontology import CONFIRMED, FINDING, REQUEST, Claim, State
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("across")
MAX_CHARS = 160
_GAP = lazy(r"차이|차액|보다|격차|빼면|\b(?:difference|gap|more than|less than|minus|exceed|compared (?:to|with))\b|\bhow much (?:more|less|higher|lower|bigger|smaller)\b")
_STORE = lazy(r"(?:넣어|바꿔|변경|추가|저장|수정)\s?(?:줘|주세요)|\b(?:set|change|store|save|put)\b")
_TWO = lazy(r"(?P<a>\d+(?:\.\d+)?)\s?(?P<u>%|퍼센트|percent|개|박스|명|개월|년|시간|units?|months?|years?)\s*(?:할인)?(?:일 ?때|이면|일|면|인 ?경우|으로 하면)?\s*(?:와|과|랑|이랑|하고|보다|vs|discount than(?: with| for| at)?|discount and|than(?: with| for| at)?|and|or)\s*(?:a |the )?(?P<b>\d+(?:\.\d+)?)\s?(?P=u)")
_ASIDE = lazy(r"(?P<p>\d{1,2}(?:\.\d+)?|100)\s?(?:%|퍼센트|프로)(?:를|을|씩)*\s*(?:매달\s*|매월\s*|다달이\s*)?(?:저축|저금|적금|모으|모아|투자|기부|떼어)[가-힣 ]*?(?:(?P<n>\d{1,2}|일)\s?년|(?P<m>\d{1,3})\s?(?:개월|달))|\b(?:save|put aside|set aside|invest) (?P<p2>\d{1,2}(?:\.\d+)?)\s?(?:%|percent) of .{0,40}?\b(?:in|over|a|per|for) ?(?P<n2>a|one|\d{1,2})? ?years?\b")
_PAY = lazy(r"월급|급여|기본급|세전|\b(?:salary|base pay|pay|wage)\b")


MAX_RESULTS = 20
_PREFIX = lazy(r"^(?:(?:what(?:'s| is) (?:the )?(?:(?:sum|total) of|difference between)|how much (?:(?:more|less|higher|lower) )?(?:are|is)|what(?:'s| is)(?= .{1,100} (?:plus|minus) )|(?:please )?(?:add(?: up)?|sum(?: up)?|total(?: up)?)) )")
_SUFFIX = lazy(r" *(?:을|를|은|는|이|가)? *(?:다 )?(?:더하|더해|더한|합치|합친|합하|합한|합쳐|합산|합은|합이|총합|플러스|빼면|빼서|차이|차액|격차)[가-힣 ]{0,15}$| (?:together|combined|in total|altogether)(?:[,. ]+how much is it)?$|[,. ]+how much is it$")
_SPLIT = lazy(r"[,，、] *(?:and )?| *[+&] *|(?<=[가-힣)])(?:이랑|랑|하고|과|와|이|보다|에서) +| +(?:and|versus|than|minus|plus) +")
_ALL = lazy(r"^(?:모든|전체|전부|모두|다|all(?: the)?)(?: (.*)|$)$|^(.*?) *(?:전부|모두|전체| 다)$")
_GENERIC = lazy(r"^(?:(?:업무|결과|합계|값|금액)(?:의|들)?|(?:job|work|result|value|amount|total)s?)(?: +(?:(?:업무|결과|합계|값|금액)(?:의|들)?|(?:job|work|result|value|amount|total)s?))*$")
_TWO_ONLY = lazy(r"^(?:둘(?:이|을|의)?|두 (?:개|업무|합계|결과)|both|the two(?: totals| results)?|them|the totals)$")
_COUNTED = lazy(r"^(?:the )?(두|세|네|다섯|여섯|two|three|four|five|six|both) +(.+)$")
_COUNTS = dict(zip("두 세 네 다섯 여섯 two three four five six both".split(), (2, 3, 4, 5, 6, 2, 3, 4, 5, 6, 2)))
_ORDINAL = lazy(r"^(?:the )?(?:(?P<ko>첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열) ?번째|(?P<n>\d{1,5}) ?(?:번째|st|nd|rd|th)|(?P<en>first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)) +")
_REQUEST = lazy(r"^(?:the )?(?:r|req[./])(?P<n>\d{1,10})(?: +|$)")
_PARTICLE = lazy(r"(?:을|를|은|는|이|가|의|보다)$")
_TOTAL_WORD = lazy(r"^(?:합계(?: 금액)?|총액|총비용|결과|totals?|grand totals?|amounts?|results?)$")
_INFIX_GAP = lazy(r"\s+(?:how much (?:more|less|higher|lower)[a-z ]*|얼마나[가-힣 ]*)$")
_ENG_GAP = lazy(r"^(?:what(?:'s| is) )?(?:the )?difference(?: between)?$")


class _Piece(NamedTuple):
    job: inquiry.Job
    number: int
    order: int
    names: Tuple[str, ...]
    title: str
    end: str


class _Row(NamedTuple):
    piece: _Piece
    cid: str


def _pieces(a: "Agent", text: str) -> List[_Piece]:
    from .skills import TripSkill
    jobs = a._jobs()
    main = a._held("main")[1]
    out = []
    seen = set()
    for job in jobs:
        skill = job.skill
        if not isinstance(skill, SpecSkill):
            continue
        n = earlier.piece_number(job)
        if skill.name in seen:
            continue
        seen.add(skill.name)
        ids = set(skill.produces)
        old = {int(num) for cid in main.claims for head, _, num in [cid.partition("@")] if head in ids and num.isdigit()}
        pieces = [(k, inquiry.Job(earlier.renumbered(skill, k), main, "main")) for k in old]
        previous = earlier.current(skill, main)
        if job.ref != "main" and previous and previous != n and previous not in old:
            pieces.append((previous, inquiry.Job(skill, main, "main")))
        pieces.extend((earlier.piece_number(j), j) for j in jobs if j.skill.name == skill.name)
        pieces = list({number: (number, j) for number, j in pieces}.values())
        # Conversations made before the shelf can still use their history.
        if not old and ("번째" in text or _ORDINAL.match(text) or _ALL.match(text) or _COUNTED.match(text)):
            prior = [c for c in main.of(REQUEST) if c.source_ref == earlier.STARTS + skill.name]
            if len(prior) > len(pieces) or not previous and n == 0:
                have = {k for k, _ in pieces}
                pieces += [(p.n, inquiry.Job(p.skill, p.state, p.ref)) for p in earlier.pieces(a.repo, skill, main) if p.n not in have]
        for order, (k, j) in enumerate(sorted(pieces, key=lambda x: x[0]), 1):
            given = earlier.name_of(j.state, k)
            names = (given, skill.kind_title, skill.title_on("", j.state), *skill.triggers)
            names += tuple(t + "서" for t in skill.triggers if t == "견적")
            title = f"{given} {skill.kind_title}" if given else skill.kind_title
            if len(pieces) > 1 and not given:
                title = f"{i18n.ordinal(order, i18n.template_lang(a.lang))} {title}"
            end = measure._ends(j, j.state)
            if links.live(j.state):
                j = inquiry.Job(j.skill, inquiry.done(j), j.ref)
            out.append(_Piece(j, k, order, tuple(x.lower() for x in names if x), title, end))
    if any(isinstance(j.skill, TripSkill) for j in jobs) or re.search(r"출장|\btrip\b", text):
        for order, x in enumerate(trips.trips(a), 1):
            ref = x.task.branch if x.task else "main"
            state = x.state.copy()
            cid = next(iter(x.skill.work))
            if x.task:
                state.claims.pop(cid, None)
            else:
                value = x.skill.costs(state)["total"]
                if value is not None:
                    state.put(Claim(cid, FINDING, value, "", label=x.skill.label(cid)))
            title = trips._title(x)
            names = (title.lower(), *[f"{city} {word}" for city in trips.CITIES[x.city]["names"] for word in ("출장", "trip")],
                     "출장", "trip", "출장 일정", "trip plan")
            out.append(_Piece(inquiry.Job(x.skill, state, ref), x.n, order, names, title, cid))
    return out


def _forms(key: str) -> Tuple[str, ...]:
    key = re.sub(r"^the ", "", key.strip())
    return key, _PARTICLE.sub("", key)


def _rest(key: str, names: Sequence[str]) -> Optional[str]:
    for name in sorted(names, key=len, reverse=True):
        if key == name or re.fullmatch(re.escape(name) + r"(?:의|s|'s|’s)", key):
            return ""
        m = re.match(re.escape(name) + r"(?:의|s|'s|’s)? +", key)
        if m:
            return key[m.end():]
    return None


def _find(key: str, pieces: Sequence[_Piece]) -> Tuple[List[_Row], bool]:
    """Resolve a whole operand, preferring a qualified name and a full label."""
    order, request = _ORDINAL.match(key), _REQUEST.match(key)
    if order and any(_rest(key[order.end():], p.names) is not None for p in pieces):
        k = inquiry._ORDINAL_KO.get(order["ko"]) or inquiry._ORDINAL_EN.get(order["en"]) or int(order["n"])
        pieces = [p for p in pieces if p.order == k]
        key = key[order.end():]
    if request:
        pieces = [p for p in pieces if p.number == int(request["n"])]
        key = key[request.end():]
    hits, qualified = [], bool(order or request)
    for p in pieces:
        j = p.job
        for form in _forms(key):
            rest = _rest(form, p.names)
            if rest and any(rest.startswith(name + " ") for name in p.names):
                rest = _rest(rest, p.names)
            named = rest is not None or bool(request)
            qualified |= named
            if rest == "" or request and not form:
                hits.append((3, _Row(p, p.end)))
                continue
            if named and rest is not None and _TOTAL_WORD.fullmatch(rest):
                hits.append((4, _Row(p, p.end)))
                continue
            for value in dict.fromkeys((form, rest or form)):
                for s in inquiry._spoken(value, j.skill, j.state):
                    if s.start == 0 and s.end == len(value):
                        exact = value in {name.lower() for name in j.skill.names(s.cid)}
                        hits.append((2 * named + exact, _Row(p, s.cid)))
    if not hits:
        return [], qualified
    best = max(score for score, _ in hits)
    rows = []
    for score, row in hits:
        if score == best and row not in rows:
            rows.append(row)
    return rows, qualified


def _scope(body: str, pieces: Sequence[_Piece]) -> Optional[List[_Row]]:
    all_, two, counted = _ALL.fullmatch(body), _TWO_ONLY.fullmatch(body), _COUNTED.fullmatch(body)
    if not (all_ or two or counted):
        return None
    key = ((all_[1] or all_[2] or "") if all_ else counted[2] if counted else "").strip()
    if not key or _GENERIC.fullmatch(key):
        selected = [_Row(p, p.end) for p in pieces]
    else:
        selected, _ = _find(key, pieces)
    want = 2 if two else _COUNTS[counted[1]] if counted else 0
    return selected if not want or len(selected) == want else []


def _operands(t: str) -> Tuple[str, bool]:
    t = t.rstrip(" ?？.!。")
    gap = bool(_GAP.search(t))
    if _ENG_GAP.fullmatch(t):
        return "the two", True
    pre = _PREFIX.match(t)
    tail = _SUFFIX.search(t)
    if pre:
        return t[pre.end():tail.start() if tail and tail.start() >= pre.end() else len(t)].strip(), gap
    trimmed = re.sub(r" *(?:얼마(?:야|예요|인가요|지|죠)?|알려 ?(?:줘|주세요))$", "", t)
    tail = _SUFFIX.search(trimmed)
    if tail:
        return trimmed[:tail.start()].strip(), gap
    less = _INFIX_GAP.search(t)
    if gap and less:
        return t[:less.start()], True
    if gap and ("보다 " in t or " minus " in t):
        return t, True
    return "", gap


def cross(a: "Agent", text: str) -> Optional[str]:
    """Read a complete cross-work expression or ask about an unresolved operand."""
    t = " ".join(text.lower().split())
    if len(t) > 2000 or _STORE.search(t) or ":" in t or "：" in t:
        return None
    body, gap = _operands(t)
    if not body:
        return None
    terms = _SPLIT.split(body)
    scoped = bool(_ALL.fullmatch(body) or _TWO_ONLY.fullmatch(body) or _COUNTED.fullmatch(body))
    if len(terms) < 2 and not scoped:
        return None
    # Numeric arithmetic and scenarios have their own readers.
    if any(re.search(r"\d", _ORDINAL.sub("", _REQUEST.sub("", key))) for key in terms):
        return None
    pieces = _pieces(a, body)
    if not pieces:
        return None
    say = inquiry._Words(a.lang)
    size = say("한 번에 결과 20개까지 합산할 수 있습니다. 더할 결과를 20개 이하로 지정해 주세요.",
               "I can add up to 20 results at a time. Choose up to 20 results.")
    unclear = say("어떤 결과를 쓸지 확인할 수 없습니다. 각 결과의 업무 이름이나 요청 번호를 알려 주세요.",
                  "I couldn't identify every result. Give the work name or request number for each result.")
    rows = _scope(body, pieces) if scoped else None
    if rows is None:
        hits = [_find(term, pieces) for term in terms]
        anchors = {r.piece for matches, _ in hits for r in matches}
        if not any(named for _, named in hits) and len(anchors) < 2 and not any(p.job.skill.name == "own" for p in anchors):
            return None
        if len(terms) > MAX_RESULTS:
            return size
        if any(len(matches) != 1 for matches, _ in hits):
            return unclear
        rows = [matches[0] for matches, _ in hits]
    if len(rows) > MAX_RESULTS:
        return size
    if len(rows) < 2 or gap and len(rows) != 2 or len({(r.piece.number, r.cid) for r in rows}) != len(rows):
        return unclear
    claims = [r.piece.job.state.get(r.cid) for r in rows]
    if any(c is None or c.status != CONFIRMED or not inquiry._number(c.value) for c in claims):
        return unclear
    units = [workunits.unit(r.piece.job.skill, r.piece.job.state, r.cid) for r in rows]
    values = [workunits.convert(c.value, u, units[0]) for c, u in zip(claims, units)]
    if any(v is None for v in values):
        return workunits.refusal(say.ko)
    parts = [f"{r.piece.title} {c.label} {u.shown(c.value, say.ko)}" for r, c, u in zip(rows, claims, units)]
    if gap:
        answer = units[0].shown(abs(values[0] - values[1]), say.ko)
        said = say(f"차이는 {answer}입니다({', '.join(parts)}).", f"The difference is {answer} ({', '.join(parts)}).")
    else:
        answer = units[0].shown(sum(values), say.ko)
        said = say(f"더하면 {answer}입니다({' + '.join(parts)}).", f"Together they are {answer} ({' + '.join(parts)}).")
    if any(r.piece.job.ref != "main" for r in rows):
        said += " " + say(*inquiry._OPEN_NOW)
    return said


def _versus(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    """The result with one value of an input beside the result with another."""
    m = _TWO.search(t)
    if not m or not _GAP.search(t) or len(re.findall(r"\d+(?:\.\d+)?", t)) != 2:
        return None
    x, y = (float(v) if "." in v else int(v) for v in (m.group("a"), m.group("b")))
    if x == y:
        return None
    left, hits = t[:m.start()] + " " + t[m.end():], []
    own = {s.name for s in settled.owners(a.skills, text)}
    for job in a._jobs():
        skill = job.skill
        if not isinstance(skill, SpecSkill) or own and skill.name not in own and any(j.skill.name in own for j in a._jobs()):
            continue
        base = inquiry.done(job)
        said = [s.cid for s in inquiry._spoken(t, skill, base) if s.cid in skill._items and skill._items[s.cid]["parse"] == "number"]
        if len(set(said)) == 1 and not any(skill._outside(said[0], v) for v in (x, y)):
            hits.append((job, base, said[0]))
    if len(hits) != 1:
        return None
    job, base, cid = hits[0]
    asked = [s.cid for s in inquiry._spoken(left, job.skill, base) if s.cid in job.skill.produces]
    runs = several.trials(job.skill, base, cid, [x, y])
    ends = asked[0] if asked else measure._ends(job, base)
    got = [s.get(ends) for _, s in runs]
    if not ends or any(c is None or not inquiry._number(c.value) for c in got):
        return None
    say, unit = inquiry._Words(a.lang), m.group("u") if m.group("u") in ("%", "개", "명", "개월", "년", "시간") else ""
    rows = ", ".join(f"{job.skill.label(cid)} {v:g}{unit}: {i18n.number(c.value)}" for (v, _), c in zip(runs, got))
    d, label = abs(got[0].value - got[1].value), got[0].label
    d = round(d, 4)
    return notes.tell(a, text, n, "across", say(f"{label} 차이는 {i18n.number(d)}입니다({rows}). 저장된 값은 바꾸지 않았습니다.", f"The {label} differs by {i18n.number(d)} ({rows}). Nothing stored was changed."), job.ref)


def _aside(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    m = _ASIDE.search(t)
    if not m or not _PAY.search(t):
        return None
    p, g = float(m.group("p") or m.group("p2")), m.groupdict()
    word = g["n"] or g["n2"] or "1"
    months = int(g["m"]) if g["m"] else 12 * (int(word) if word.isdigit() else 1)
    for job in a._jobs():
        if not isinstance(job.skill, SpecSkill) or isinstance(job.skill, ListSkill):
            continue
        state: State = inquiry.done(job)
        said = [s.cid for s in inquiry._spoken(t, job.skill, state) if inquiry._number(state.get(s.cid).value)]
        if not said and not job.skill.owns(t):
            continue
        cid = said[0] if said else next((i["id"] for i in job.skill.inputs if i["parse"] == "number" and state.get(i["id"]) is not None), "")
        c = state.get(cid) if cid else None
        if c is None or not inquiry._number(c.value):
            continue
        x = round(c.value * p / 100 * months, 2)
        x, say = int(x) if float(x).is_integer() else x, inquiry._Words(a.lang)
        return notes.tell(a, text, n, "across", say(f"{months}개월이면 {i18n.number(x)}입니다({c.label} {i18n.number(c.value)} × {p:g}% × {months}개월, 이자 제외).",
                                                    f"{i18n.number(x)} in {months} months ({c.label} {i18n.number(c.value)} × {p:g}% × {months}, without interest)."), job.ref)
    return None


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    if len(t) <= MAX_CHARS and not _STORE.search(t) and inquiry._asks(t):
        for read in (_aside, _versus):
            got = read(a, t, text, n)
            if got is not None:
                _log.info("req.%d: %s", n, read.__name__.strip("_"))
                return got
    return None


__all__ = ["answer"]
