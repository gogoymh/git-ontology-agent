"""What people say after a list is made, in the words they use: "저녁 2만원도 있어", "휴지도", "계란 샀어", "다시 넣어줘",
"점심이랑 커피 금액 서로 바꿔줘", "개발이 이틀 늦어졌어", "추세가 어때?", "그래프로 보여줘", "누가 누구한테 얼마 보내?".

A change is one correction of the list, like every other (see goa.listing). A picture or a trend only writes an answer."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, listask, listkinds, lists, log, notes, numerals, orders, settled, stages
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, Claim
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("listfollow")
term = later("term")

WIDE = 60        # columns of a picture
_BAR = "█"
_ONE = {"한": 1, "하나": 1, "두": 2, "둘": 2, "이틀": 2, "하루": 1, "세": 3, "셋": 3, "사흘": 3, "네": 4, "넷": 4, "나흘": 4, "다섯": 5, "닷새": 5, "one": 1, "a": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_N = r"(?P<n>\d{1,4}|한|두|세|네|다섯|하나|둘|셋|넷|one|two|three|four|five|a)"
_ALSO = lazy(r"^\W*(?:아 ?맞다|참|그리고|또|아)?[\s,]*(?P<item>[^?？\n]{1,60}?)(?:도|까지)\s*(?:(?:있|들|썼|냈|나갔|결제했|샀)(?:어|었어|다|었다|음|습니다|었습니다)?(?:요)?|넣어 ?(?:줘|주세요)|추가(?:해 ?줘|해 ?주세요)?|사야 ?(?:해|돼|함)|필요해|포함(?:해 ?줘)?)?\W*$")
_ALSO_EN = lazy(r"^\W*(?:oh,? )?(?:(?:and |also |plus )+(?:add |there (?:was|is) |i (?:had|bought|spent) )?|add |there(?: is|['’]s| was) also |we (?:also )?need )(?:some |the )?(?P<item>[a-z][^?\n]{0,50}?)(?: too| as well| to (?:it|the list))?\W*$", re.IGNORECASE)
_PUT_BACK = lazy(r"^\W*(?:아니다\s*|그냥\s*)?(?:(?P<name>.{1,30}?)(?:은|는|을|를|도)?\s+)?(?:다시|도로)\s*(?:넣어|추가해|살려|포함해)\s?(?:줘|주세요|줄래|놔)?(?:요)?\W*$|^\W*(?:please )?(?:put|add) (?P<en>it|that|them|the [a-z ]{1,30}|[a-z]{2,30}) back(?: in)?\W*$")
_SWAP = lazy(r"(?:서로|맞)\s?(?:바꿔|교환)|뒤바뀌|\bswap\b|\bthe other way (?:round|around)\b")
_LATE = lazy(rf"(?:(?P<n>\d{{1,3}})\s?(?P<u>일|주)|(?P<w>하루|이틀|사흘|나흘|닷새|일주일|한 ?주|두 ?주))\s*(?:정도|쯤)?\s*(?:더\s*)?(?P<how>늦어|밀려|밀렸|지연|길어|늘어|걸려|걸릴|걸렸|빨라|줄어|단축)"
             r"|\b(?:takes?|took|needs?|slipped|slips|delayed|is|runs?)\b.{0,12}?(?P<n_en>\d{1,3}|one|two|three|four|five|a)\s(?P<u_en>days?|weeks?)\s(?P<how_en>longer|late|more|behind|shorter|less|earlier|early|over)\b|\b(?:slipped|delayed) by (?P<n_en2>\d{1,3}|one|two|three|four|five|a)\s(?P<u_en2>days?|weeks?)\b")
_TREND = lazy(r"추세|추이|흐름|(?:늘|줄|오르|떨어지|증가|감소|성장)(?:고 ?있|하는 ?중|었|는 ?(?:중|편))|\btrend\b|\b(?:going|growing|rising|falling) ?(?:up|down)?\b|\bhow (?:is|are) (?:it|they|sales) (?:doing|changing|going)\b")
_CHART = lazy(r"그래프|차트|막대 ?(?:그림|그래프)?|간트|시각화|그림으로|\b(?:chart|graph|gantt|plot|bars?)\b")
_WHO_PAYS = lazy(r"누가\s*(?:누구|누굴|얼마)|누구(?:한테|에게)|(?:얼마씩?|돈)[^?]{0,6}(?:보내|주면|줘야|내야)|어떻게 ?(?:정산|보내)|\bwho (?:owes|pays|sends)\b|\bhow do we settle\b")
_BOUGHT = lazy(r"^\W*(?P<names>[^\d?？]{1,60}?)(?:은|는|을|를|도|이랑|랑)?\s*(?:다\s*|이미\s*|방금\s*)?(?:샀|구입했|구매했|담았|챙겼|사 ?왔|샀음|구했)(?:어|다|음|습니다|어요|지)?(?:요)?\W*$"
               r"|^\W*(?:i |we |i['’]ve |we['’]ve |already )*(?:got|bought|picked up|have|grabbed) (?:the |some )?(?P<en>[a-z][a-z ,]{1,60}?)(?: already)?\W*$")
_REMAINING = lazy(r"(?:뭐|뭘|무엇|어떤 ?(?:거|것)|몇 ?(?:개|가지))\s*(?:가|이|를|을)?\s*(?:더\s*)?(?:남|안 ?샀|사야|빠졌|살)|남은 ?(?:거|것|건|품목|항목)|(?:뭐|뭘) (?:더 )?사|안 ?산|\bwhat(?: is|['’]s| do (?:i|we)) (?:still )?(?:left|missing|need|have to (?:buy|get))|\bleft to buy\b")
_TOTALS = lazy(r"(?:얼마나|얼마|몇\s?\S{0,4}|총|모두|전부|합계|다 ?해서|합쳐서?)(?=.*(?:뛰|달렸|달린|했|먹|운동|걸었|탔|칼로리|열량|매출|팔|거리|합계|이야|야|$|\?))|\b(?:total|how (?:much|far|many)|altogether|in all)\b")
_DID = lazy(r"^\W*(?:(?:오늘|어제|그리고)\s*)?(?P<item>.{1,30}?\d[^?？]{0,12}?)\s*(?:을|를)?\s*(?:더\s*)?(?:뛰었|뛰었음|달렸|했|걸었|탔|먹었|수영했|팔았|벌었)(?:어|다|음|습니다|어요)?(?:요)?\W*$|^\W*(?:i )?(?:ran|did|walked|swam|cycled|ate|had) (?P<en>\d[\d.,]*\s?[a-z]+) (?:on|for|at|in) (?P<day>[a-z]+)\W*$")
_MORE = lazy(rf"^\W*(?P<name>.{{1,30}}?)(?:은|는|을|를|도|에)?\s+{_N}\s?(?:개|표|병|봉지|통|팩|박스|장|권|마리|명|잔)?\s*(?:만\s*)?(?:(?:더|추가)\s*(?:추가|사|살래|사자|필요해|넣어)?)\s*(?:해)?\s?(?:줘|주세요|요)?\W*$")
_MORE_EN = lazy(rf"^\W*(?:add |give )?{_N} (?:more|extra) (?:votes? (?:for|to) )?(?P<name>[a-z][a-z ]{{0,29}}?)\W*$")
_BUDGET_ASK = lazy(rf"^\W*(?:이번 ?(?:달|주) |총 |전체 )?예산(?:은|을|이)?\s*(?P<n>{arith.AMOUNT})\s?원?\s*(?:이고|인데|이면|면|이라면|에서|이니까)[,\s]*(?:지금\s*|이제\s*)?(?:얼마(?:나)?\s*(?:남|더 ?(?:쓸|써))|남은 ?(?:예산|돈|금액))[가-힣 ]*\W*$"
                   rf"|^\W*(?:(?:the|my|our) budget is |(?:with|on) (?:a |my )?budget of |out of )[₩$]?(?P<en>{arith.AMOUNT})(?: won)?[,.; ]*(?:so )?how much (?:is |do i have |money is )?(?:left|remains)[a-z ]*\W*$")
_ANY_LEFT = lazy(r"^\W*(?:그럼|그러면|이제|결국)?\s*(?:한 ?달에\s*|이번 ?달\s*)?(?:얼마(?:나|가)?\s*(?:남|저축)|남는 ?(?:돈|금액))[가-힣 ]*\W*$|^\W*(?:so )?how much (?:is |do i have |money is )?(?:left|remains)[a-z ]*\W*$")


def _count(word: str) -> int:
    word = word.strip()
    return int(word) if word.isdigit() else _ONE.get(word, 0)


def answer(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    if len(t) > 200 or inquiry._WHY.search(t):
        return None
    say = inquiry._Words(a.lang)
    for job in jobs:
        kind = job.skill.kind
        for read in (_aim, _both, _several, _more, _put_back, _swap, _late, _pays, _bought, _remaining, _trend, _picture, _did, _in_all, _extra):
            got = read(a, t, text, n, job, say)
            if got is not None:
                _log.info("req.%d: %s of a list of %s", n, read.__name__.strip("_"), kind)
                return got
    return None


def _rows(job: "inquiry.Job") -> List[Tuple[str, str, Any]]:
    return job.skill.amounts(inquiry.done(job))


def _named(t: str, job: "inquiry.Job") -> List["listask.Row"]:
    return listask._named(t, [listask.Row(str(i), x, 0) for i, x in job.skill.items])[0]


def _tell(a: "Agent", text: str, n: int, said: str, job: "inquiry.Job") -> List["Answer"]:
    return notes.tell(a, text, n, "list", said, job.ref)


# --- changes ---------------------------------------------------------------------------------------------------------------
def _both(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"예산 10만원인데 얼마 남았어?": the budget is a condition of the list, and what is left of it is asked."""
    if job.skill.kind == listkinds.LEDGER and _ANY_LEFT.match(t):
        c = inquiry.done(job).get(job.skill.name + ".left")
        came, went = (inquiry.done(job).get(f"{job.skill.name}.{x}") for x in ("in", "out"))
        if c is None or came is None or went is None:
            return None
        over = c.value < 0
        return _tell(a, text, n, say(f"{i18n.number(abs(c.value))} {'모자랍니다' if over else '남습니다'}(수입 {i18n.number(came.value)} − 지출 {i18n.number(went.value)}).",
                                     f"{'You are ' if over else ''}{i18n.number(abs(c.value))} {'short' if over else 'is left'} ({i18n.number(came.value)} in − {i18n.number(went.value)} out)."), job)
    m = _BUDGET_ASK.match(t) if job.skill.kind in (lists.SPENT, listkinds.SUBS) else None
    if not m:
        return None
    x = arith.amount(m.group("n") or m.group("en"))
    x = int(x) if float(x).is_integer() else x
    total = next((c.value for c in [inquiry.done(job).get(job.skill.name + ".total")] if c is not None), None)
    if total is None:
        return None
    a._notices.append(say(f"예산에서 {i18n.number(x - total)} 남았습니다." if x >= total else f"예산을 {i18n.number(total - x)} 넘었습니다.",
                          f"{i18n.number(x - total)} is left of the budget." if x >= total else f"You are {i18n.number(total - x)} over the budget."))
    return listask._correct(a, text, n, job, [Claim(job.skill.name + ".budget", CONSTRAINT, x, label=say("예산", "budget"))])


_AIM = lazy(rf"(?:총액?|합계|전체|모두|다\s?해서)(?:을|를|이|가)?\s*(?P<n>{arith.AMOUNT})\s?원?(?:을|를|에|으로|이|로)?\s*(?:맞추|맞춰|되|만들|나오|안\s?넘)[가-힣]*(?:려면|면|게)|\bfor (?:a |the )?total (?:of|to be) [₩$]?(?P<en>{arith.AMOUNT})|\b(?:to|if) (?:make|get|keep|the) (?:the )?total (?:is |be |at |to |of )*[₩$]?(?P<en2>{arith.AMOUNT})")


def _aim(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"총 70만원 맞추려면 식비가 얼마여야 해?": what one item can be for the total to come out so. Nothing is changed."""
    t = numerals.plain(t)
    m = _AIM.search(t) if job.skill.kind in (lists.SPENT, lists.TABLE) else None
    if not m:
        return None
    rows = _rows(job)
    said = [r for r in _named(t[:m.start()] + " " + t[m.end():], job)]
    if len(said) != 1 or not re.search(r"얼마|몇|[?？]|\bwhat\b|\bhow much\b", t):
        return None
    goal = arith.amount(m.group("n") or m.group("en") or m.group("en2"))
    goal = int(goal) if float(goal).is_integer() else goal
    now = next(v for _, x, v in rows if x == said[0].name)
    rest = sum(v for _, _, v in rows) - now
    want, name = goal - rest, said[0].name
    if want < 0:
        return _tell(a, text, n, say(f"{name} 없이도 나머지가 {i18n.number(rest)}이라 총 {i18n.number(goal)}에 맞출 수 없습니다.", f"The other items already come to {i18n.number(rest)}, more than {i18n.number(goal)}."), job)
    return _tell(a, text, n, say(f"{i18n.josa(name, '은/는')} {i18n.number(want)}이어야 합니다(총 {i18n.number(goal)} − 나머지 {i18n.number(rest)}, 지금은 {i18n.number(now)}). 저장된 값은 바꾸지 않았습니다.",
                                 f"{name} has to be {i18n.number(want)} ({i18n.number(goal)} − {i18n.number(rest)} for the rest; it is {i18n.number(now)} now). Nothing stored was changed."), job)


def _several(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"커피는 5000원으로 바꾸고 저녁 20000원 추가해줘": every order of the message in one correction."""
    from . import listing
    if inquiry._asks(t) and re.search(r"[?？]", t) or inquiry.supposes(t):
        return None
    parts = orders.cut(text)
    if len(parts) < 2 or not (listing._REMOVE.search(t) or listing._ADD.search(t)):
        return None
    skill, items, claims, unread, mixed = job.skill, list(job.skill.items), [], [], set()  # type: Any, List[Tuple[int, str]], List[Claim], List[str], set
    i, last = listing.next_item(job), ""
    for part in parts:
        low = part.lower()
        gone = [int(r.cid) for r in _named(low, job) if listing._only(low, r.name)] if listing._REMOVE.search(low) else []
        got = [] if gone else skill.interpret(part, "probe", job.state, 0)
        new = None if gone or got and not listing._ADD.search(low) else listing.item_in(part if listing._ADD.search(low) or last != "add" else part + (" 추가해줘" if say.ko else ""), skill)
        if gone:
            items, last = [(k, x) for k, x in items if k not in gone], "drop"
        elif new is not None and not new.unclear and not any(x.lower() == new.name.lower() for _, x in items) and new.name.lower() not in unread:
            items.append((i, new.name))
            claims += lists.item_claims(new, skill.name, i, f"req.{n}", a.lang, skill.kind)
            i, last = i + 1, "add"
        elif got:
            claims, last = [*claims, *got], "change"
        else:
            unread.append(part)
            continue
        mixed.add(last)
    if not items or not mixed or len(mixed) < 2 and not (unread and mixed) and not (mixed == {"drop"}) and not (mixed == {"add"}):
        return None
    if len(items) > lists.MAX_ITEMS:
        return None
    if unread:
        a._notices.append(say(f"‘{', '.join(unread)[:60]}’ 부분은 읽지 못해 반영하지 않았습니다.", f"I could not read “{', '.join(unread)[:60]}”, so that part changed nothing."))
    _log.info("req.%d gives %d orders to %s, %d unread", n, len(parts), skill.name, len(unread))
    if items == list(skill.items):
        return listask._correct(a, text, n, job, claims)
    return listing._commit(a, text, n, job, items, claims)


def _more(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"우유 하나 더", "짜장 한 표 추가", "one more milk": that many more of what is there."""
    if job.skill.kind not in listkinds.KINDS or not listkinds.KINDS[job.skill.kind].moves:
        return None
    m = _MORE.match(t) if not t.isascii() else _MORE_EN.match(t)
    said = _named(m.group("name"), job) if m else []
    c = job.state.get(f"{job.skill.name}.a{said[0].cid}") if len(said) == 1 else None
    by = _count(m.group("n")) if m else 0
    if c is None or not by or type(c.value) not in (int, float) or lists._singular(m.group("name").strip()) != lists._singular(said[0].name.lower()):
        return None
    return listask._correct(a, text, n, job, [Claim(c.id, ASSUMPTION, c.value + by, label=c.label)])


def _put_back(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """An item taken out before comes back with the values it had."""
    from . import listing
    m = _PUT_BACK.match(t)
    if not m:
        return None
    here = {i for i, _ in job.skill.items}
    gone: Dict[int, str] = {}
    for c in job.state.claims.values() if hasattr(job.state.claims, "values") else job.state:
        k = re.fullmatch(re.escape(job.skill.name) + r"\.([auqdg])(\d+)", c.id)
        if k and int(k.group(2)) not in here:
            words = lists.field_word(job.skill.kind, k.group(1))
            name = next((c.label[:-len(w) - 1] for w in words.values() if w and re.sub(r"\([^)]*\)$", "", c.label).endswith(" " + w)), re.sub(r"\([^)]*\)$", "", c.label).rpartition(" ")[0])
            gone[int(k.group(2))] = name
    said = re.sub(r"^the ", "", (m.group("name") or m.group("en") or "").strip())
    if said and said not in ("그거", "이거", "it", "that", "them"):
        gone = {i: x for i, x in gone.items() if x.lower() == said}
    if not gone:
        return None
    i = max(gone)
    if len(gone) > 1 and not said:
        names = ", ".join(gone.values())
        return _tell(a, text, n, say(f"뺀 항목이 {len(gone)}개입니다: {names}. ‘{gone[i]} 다시 넣어줘’처럼 하나를 말씀해 주세요. 바꾼 것은 없습니다.", f"{len(gone)} items were taken out: {names}. Name one, like “put {gone[i]} back”. Nothing was changed."), job)
    return listing._commit(a, text, n, job, sorted([*job.skill.items, (i, gone[i])]), [])


def _swap(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    said = _named(t, job) if _SWAP.search(t) and "?" not in t else []
    if len(said) != 2 or job.skill.kind == listkinds.ROSTER:
        return None
    x, y = said
    claims = []
    for f in "aqud":
        p, q = (job.state.get(f"{job.skill.name}.{f}{r.cid}") for r in (x, y))
        words = lists.field_word(job.skill.kind, f).values()
        if p is None or q is None or f in "qu" and re.search(r"수량|단가|개수|quantity|price", t) and not any(w and w in t for w in words):
            continue
        claims += [Claim(p.id, p.type, q.value, label=p.label), Claim(q.id, q.type, p.value, label=q.label)]
    return listask._correct(a, text, n, job, claims) if claims else None


def _late(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"개발이 이틀 늦어졌어": the stage takes that much longer."""
    m = _LATE.search(t) if job.skill.kind == lists.PLAN and not re.search(r"[?？]", t) and not inquiry.supposes(t) else None
    said = _named(t, job) if m else []
    if not m or len(said) != 1:
        return None
    g = m.groupdict()
    word = (g["w"] or "").replace(" ", "")
    week = word in ("일주일", "한주", "두주") or (g["u"] or g["u_en"] or g["u_en2"] or "").startswith(("주", "week"))
    k = {"일주일": 1, "한주": 1, "두주": 2}.get(word) or _count(word or g["n"] or g["n_en"] or g["n_en2"] or "")
    job.skill._seen(job.state)
    by = k * ((5 if job.skill._weekdays else 7) if week else 1) * (-1 if re.match(r"빨라|줄어|단축|short|less|earl", g["how"] or g["how_en"] or "") else 1)
    c = job.state.get(f"{job.skill.name}.d{said[0].cid}")
    if not k or c is None or c.value + by <= 0:
        return None
    return listask._correct(a, text, n, job, [Claim(c.id, ASSUMPTION, c.value + by, label=c.label)])


def _bought(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    m = _BOUGHT.match(t) if job.skill.kind == listkinds.SHOPPING else None
    if not m:
        return None
    said = _named(m.group("names") or m.group("en"), job)
    if not said:
        return None
    return listask._correct(a, text, n, job, [Claim(f"{job.skill.name}.got{r.cid}", ASSUMPTION, say("샀음", "bought"), label=say(f"{r.name} 구입", f"{r.name} bought")) for r in said])


def _did(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"일요일에 8km 뛰었어": one more entry of a log."""
    m = _DID.match(t) if job.skill.kind in (listkinds.WORKOUT, listkinds.MEALS, listkinds.SERIES) else None
    if not m:
        return None
    said = f"{m.group('day')[:3].title()} {m.group('en')}" if m.group("en") else re.sub(r"(?<=[가-힣])에(?:는|도)?(?=\s)", "", text[m.start("item"):m.end("item")])
    return _new(a, said, text, n, job)


def _extra(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"저녁 2만원도 있어", "also dinner 20000", "휴지도": one more item."""
    m = _ALSO.match(text) if not t.isascii() else _ALSO_EN.match(text)
    if not m or job.skill.kind == lists.QUOTE and not re.search(r"\d", m.group("item")):
        return None
    return _new(a, m.group("item").strip(), text, n, job)


def _new(a: "Agent", said: str, text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    from . import listing
    x = listing.item_in(said, job.skill)
    if x is None or x.unclear or len(job.skill.items) >= lists.MAX_ITEMS:
        return None
    have = {y.lower() for _, y in job.skill.items}
    if x.name.lower() in have and job.skill.kind not in (listkinds.WORKOUT, listkinds.MEALS):
        return None
    name, k = x.name, 2
    while name.lower() in have:   # the second run of a day is an entry of its own
        name, k = f"{x.name} {k}", k + 1
    i = listing.next_item(job)
    return listing._commit(a, text, n, job, [*job.skill.items, (i, name)], lists.item_claims(x._replace(name=name), job.skill.name, i, f"req.{n}", a.lang, job.skill.kind))


# --- questions ----------------------------------------------------------------------------------------------------------------
def _pays(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    said = pays(t, job, say)
    return _tell(a, text, n, said, job) if said else None


def pays(t: str, job: "inquiry.Job", say: Any) -> str:
    """Who sends how much to whom, for a question that asks for it; "" for any other."""
    if job.skill.kind != lists.SPLIT or not _WHO_PAYS.search(t) or settled.CHANGE.search(t):
        return ""
    state = inquiry.done(job)
    sent, share = (state.get(f"{job.skill.name}.{x}") for x in ("transfers", "share"))
    if sent is None or share is None:
        return ""
    moves = re.findall(r"([^,]+?) → (.+?) ([\d,]+\d|\d)원?(?=, |$)", str(sent.value))
    if not moves:
        return f"{sent.value}."
    ko = ", ".join(f"{i18n.josa(x.strip(), '이/가')} {v}원을 {y}에게" for x, y, v in moves)
    return say(f"{ko} 보내면 됩니다. 한 사람당 {i18n.number(share.value)}원씩 내는 셈입니다.", f"{', '.join(f'{x.strip()} sends {v} to {y}' for x, y, v in moves)}. That makes {i18n.number(share.value)} each.")


def _remaining(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if job.skill.kind != listkinds.SHOPPING or not _REMAINING.search(t) or settled.CHANGE.search(t):
        return None
    got = [x for i, x in job.skill.items if job.state.get(f"{job.skill.name}.got{i}") is not None and job.state.get(f"{job.skill.name}.got{i}").status == CONFIRMED]
    left = []
    for (i, name), (_, _, v) in zip(job.skill.items, _rows(job)):
        if name not in got:
            unit = job.state.get(f"{job.skill.name}.y{i}")
            left.append(f"{name} {i18n.number(v)}{unit.value if unit is not None and unit.value else ''}")
    done = say(f" 산 것은 {', '.join(got)}입니다.", f" Bought: {', '.join(got)}.") if got else ""
    return _tell(a, text, n, (say(f"남은 것은 {', '.join(left)}입니다.", f"Left to buy: {', '.join(left)}.") if left else say("다 샀습니다.", "Everything is bought.")) + done, job)


def _trend(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if job.skill.kind not in (listkinds.SERIES, listkinds.WORKOUT, listkinds.FLOW) or not _TREND.search(t) or settled.CHANGE.search(t) and not re.search(r"늘고|줄고|오르고", t):
        return None
    rows = _rows(job)
    steps = [f"{rows[0][1]} {i18n.number(rows[0][2])}"]
    for (_, _, was), (_, name, now) in zip(rows, rows[1:]):
        by = f"{(now - was) / was * 100:+.1f}".rstrip("0").rstrip(".") + "%" if was else i18n.number(now - was)
        steps.append(f"{name} {i18n.number(now)}({by})")
    ups = [y[2] - x[2] for x, y in zip(rows, rows[1:])]
    first, last = rows[0][2], rows[-1][2]
    ko = "계속 늘었습니다" if all(x > 0 for x in ups) else "계속 줄었습니다" if all(x < 0 for x in ups) else "변화가 없습니다" if not any(ups) else "오르내렸습니다"
    en = "It went up every time" if all(x > 0 for x in ups) else "It went down every time" if all(x < 0 for x in ups) else "It did not change" if not any(ups) else "It went up and down"
    whole = f"{(last - first) / first * 100:+.1f}".rstrip("0").rstrip(".") + "%" if first else i18n.number(last - first)
    return _tell(a, text, n, say(f"{ko}. {' → '.join(steps)}. 처음과 비교하면 {whole}입니다.", f"{en}: {' → '.join(steps)}. From the first to the last: {whole}."), job)


def _in_all(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if job.skill.kind not in (listkinds.WORKOUT, listkinds.MEALS, listkinds.SERIES) or not _TOTALS.search(t) or settled.CHANGE.search(t) or inquiry.supposes(t) or re.search(r"\d|평균|추|\baverage\b", t) \
            or _named(t, job) or listask._BIGGEST.search(t) or listask._SMALLEST.search(t):
        return None
    rows = _rows(job)
    unit = job.state.get(f"{job.skill.name}.y{job.skill.items[0][0]}")
    u = str(unit.value) if unit is not None and unit.value else ""
    parts = ", ".join(f"{x} {i18n.number(v)}{u}" for _, x, v in rows)
    whole = i18n.number(round(sum(v for _, _, v in rows), 6)) + u
    return _tell(a, text, n, say(f"모두 {whole}입니다({parts}).", f"{whole} in all ({parts})."), job)


def _picture(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    got = chart(t, job, a.lang)
    return notes.tell(a, text, n, got.kind, got.text, got.ref) if got is not None and not settled.CHANGE.search(t) else None


def _pad(name: str, wide: int) -> str:
    return name + " " * max(0, wide - term.width(name))


def bars(rows: Sequence[Tuple[str, Any, str]]) -> str:
    """One line for each (name, amount, how it is written): the longest line takes `WIDE` columns."""
    names = [term.truncate(x, 16) for x, _, _ in rows]
    wide, most = max(map(term.width, names)), max(max((abs(v) for _, v, _ in rows)), 1e-9)
    room = max(8, WIDE - wide - 2 - max(term.width(s) for _, _, s in rows))
    return "\n".join(f"{_pad(x, wide)} {(_BAR if v >= 0 else '▒') * max(1 if v else 0, round(abs(v) / most * room))} {s}" for x, (_, v, s) in zip(names, rows))


def chart(t: str, job: "inquiry.Job", lang: str) -> Optional["inquiry.Reply"]:
    """The items as bars, or the stages of a schedule on their days."""
    if not _CHART.search(t.lower()) or not isinstance(job.skill, lists.ListSkill):
        return None
    say, skill = inquiry._Words(lang), job.skill
    state = inquiry._finish(skill, job.state.copy())
    if skill.kind == lists.PLAN:
        rows = [(x, *(state.get(f"{skill.name}.{f}{i}") for f in "be")) for i, x in skill.items]
        if any(b is None or e is None or not b.value or not e.value for _, b, e in rows):
            return None
        spans = [(x, datetime.date.fromisoformat(b.value), datetime.date.fromisoformat(e.value)) for x, b, e in rows]
        start, end = min(b for _, b, _ in spans), max(e for _, _, e in spans)
        days, wide = stages.count(start, end, False), max(term.width(term.truncate(x, 16)) for x, _, _ in spans)
        room = max(8, min(days, WIDE - wide - 14))
        at = lambda d: (d - start).days * room // days  # noqa: E731
        lines = [f"{_pad(term.truncate(x, 16), wide)} {'·' * at(b)}{_BAR * max(1, at(e + datetime.timedelta(1)) - at(b))}{'·' * (room - max(at(e + datetime.timedelta(1)), at(b) + 1))} {b.month}/{b.day}~{e.month}/{e.day}" for x, b, e in spans]
        return inquiry.Reply("list", say(f"{start}부터 {end}까지의 일정입니다.\n", f"The schedule from {start} to {end}.\n") + "\n".join(lines), job.ref)
    amounts = [r for r in skill.amounts(state) if type(r[2]) in (int, float)]
    if not amounts:
        return None
    return inquiry.Reply("list", say(f"{skill.kind_title} 그래프입니다.\n", f"The {skill.kind_title} as bars.\n") + bars([(x, v, i18n.number(v) + skill.unit) for _, x, v in amounts]), job.ref)


__all__ = ["answer", "bars", "chart"]
