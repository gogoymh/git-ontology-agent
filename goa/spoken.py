"""Lists told the way people talk, not as "name amount, name amount".

    셋이서 여행 갔는데 민수가 숙소 24만원 내고 지은이가 렌터카 9만원 냈어. 정산해줘     who paid, and who paid nothing
    오늘 쓴 돈 점심 9천원 커피 4500 버스 1500                                        amounts with nothing between them
    기획 끝나면 바로 디자인 5일 넣어줘 / 디자인은 개발이랑 동시에 5일                  a stage and its place in the schedule
    택시비 반은 회사가 내줘 / 철수도 커피 만원 냈어 / 우유 사기 추가하고 메일은 지워줘

`first` reads the beginning of a list for goa.lists; `answer` reads what is said of the list there is. Both take a message only
when all of it is understood, and leave any other to the readers after them."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, log, notes
from .ontology import ASSUMPTION, CONSTRAINT, FINDING, Claim
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("spoken")
listask, listing, lists, limits, settled, stages, todo = map(later, ("listask", "listing", "lists", "limits", "settled", "stages", "todo"))

MAX_CHARS = 300
MAX_PEOPLE = 40
_COUNT_KO = {"둘": 2, "셋": 3, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "두": 2, "세": 3, "네": 4}
_COUNT_EN = {w: k for k, w in enumerate("two three four five six seven eight nine ten".split(), 2)}
_AMOUNT = rf"[₩$]?(?:{arith.AMOUNT})\s?(?:원|won\b|krw\b|dollars?\b|달러)?"
_ENDS = r"[\s.!~]*$"

# --- who paid -------------------------------------------------------------------------------------------------------------------
_SETTLES = lazy(r"정산|더치|n ?빵|나눠 ?내|나누자|똑같이 ?나|\bsplit\b|\bsettle\b|\bsplitting\b", re.IGNORECASE)
_PAID_KO = lazy(rf"(?<![가-힣a-z])(?P<who>[가-힣]{{1,5}}?|[a-z]{{1,12}})(?:이가|가|이|은|는|도)\s+(?:[가-힣]{{1,6}}에서\s+)?(?P<what>[가-힣 ]{{0,14}}?)\s*(?P<p>{_AMOUNT})\s*(?:을|를|어치)?\s*(?:더\s*)?(?:(?:냈|썼|결제했|계산했|긁었|냄|내|쓰|결제하|계산하)(?:어요?|고|으며|는데|습니다|음|지)?)?", re.IGNORECASE)
_PAID_EN = lazy(rf"\b(?P<who>[a-z]{{1,14}}) (?:has )?(?:paid|spent|put in|covered)(?: for)?\s+(?:the (?P<w1>[a-z ]{{1,16}}?),? )?(?P<p>{_AMOUNT})(?: (?:for|on) (?:the )?(?P<what>[a-z]{{1,14}}))?", re.IGNORECASE)
_NONE_KO = lazy(r"(?<![가-힣a-z])(?P<who>[가-힣]{1,5}?|[a-z]{1,12})(?:이는|이가|은|는|이|가)?\s*(?:(?:아무것도|하나도|한 ?푼도|돈을?|아직)\s*)*(?:(?:안|못)\s?(?:냄|냈|썼|내|씀)|낸 ?(?:것|거|돈)(?:이|은)? ?없|0원)(?:어요?|고|음|습니다|는데|지)?", re.IGNORECASE)
_NONE_EN = lazy(r"\b(?P<who>[a-z]{1,14}) (?:paid|spent|put in) nothing\b|\b(?P<who2>[a-z]{1,14}) did(?: not|n['’]t) pay(?: anything)?\b", re.IGNORECASE)
_HEADS = lazy(r"(?:우리\s*)?(?<![가-힣])(?P<ko>둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)(?:이서|이|명이서|명이|명)?(?![가-힣])|(?:우리\s*)?(?P<n>\d{1,2}|두|세|네)\s?(?:명|사람)(?:이서|이|은|끼리)?(?:\s*(?:인데|이고))?|\b(?:between|among|for|by|the) (?P<en>\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)(?: (?:people|of us|friends|ways))?\b|\b(?P<en2>\d{1,2}|two|three|four|five|six) (?:of us|people|friends|ways)\b", re.IGNORECASE)
_SAID_TOTAL = lazy(rf"\b(?:a|the|our) (?P<p>{_AMOUNT}) (?:[a-z]+ ){{0,1}}?(?:dinner|lunch|bill|trip|tab|meal|check|cost|total|[a-z]{{3,12}})\b", re.IGNORECASE)
_SETTLE_REST = lazy(r"^(?:정산(?:해|하자|좀|하면)?(?:줘요?|주세요|줄래)?|더치 ?페이|n ?빵|나눠(?:줘요?|주세요|줄래)?|내자|똑같이|나누자|부탁(?:해|드려)?|줘요?|주세요|줄래|좀|해|우리|여행|놀러|밥|먹|다녀왔|갔(?:는데|어|다|다가|다왔)|왔는데|같이|함께|그리고|이서|이|서|에서|모임|했는데|끼리|어떻게|누가|누구|얼마|보내|야|돼|되|할까|하면"
                     r"|split|settle(?: up)?|between|and|it|evenly|the|a|bill|please|how|we|us|who|owes|whom|what|should|dinner|trip|lunch|went|on|equally|costs?)$", re.IGNORECASE)
_TOGETHER = lazy(r"(?<![가-힣])(?:[가-힣]{1,5}?(?:이랑|랑|하고|와|과|,)\s{0,2}){2,8}(?=(?:우리 )?(?:셋|넷|다섯|여섯|일곱|여덟|\d{1,2}\s?명)(?:이|에)?)")
_EVENT = lazy(r"^\s*(?:[가-힣]{1,8}\s){0,2}[가-힣]{0,6}(?:갔|갔다 ?왔|먹었|다녀왔|놀았|마셨|봤|묵었|탔|모였|만났)(?:는데|어|고|다가|다)?(?=[\s,.])")
_ME = lazy(r"^(?:내|나|제|저)$")
_NOT_WHO = lazy(r"^(?:오늘|어제|합계|총액?|각자|모두|다|금액|시작일?|종료일?|예산|총|돈|비용|나머지|total|we|they|it|this|that|and)$", re.IGNORECASE)

# --- money spent ----------------------------------------------------------------------------------------------------------------
_SPENT_HEAD = lazy(r"^\W*(?:(?:오늘|어제|그제|이번 ?(?:주|달)|지난 ?(?:주|달)|주말에?|아침에?)\s*)?(?:내가\s*)?(?:쓴 ?(?:돈|거|것|비용)|지출(?: ?내역)?|나간 ?돈|산 ?(?:거|것))(?:은|는|이|:)?\s+(?P<body>.+?)(?:\s*(?:이야|야|썼어|썼다|입니다|정리해\s?줘|합쳐\s?줘|더해\s?줘))?\W*$|^\W*(?:today i spent|i spent|spent today:?|what i spent today:?)\s+(?P<en>.+?)\W*$", re.IGNORECASE)
_PAIR = lazy(rf"\s*(?:,\s*)?(?:그리고\s+)?(?P<name>[가-힣a-z][가-힣a-z ]{{0,14}}?)\s*(?:에|으로|로)?\s*(?P<p>{_AMOUNT})(?=[\s,]|$)", re.IGNORECASE)


def _money(said: str) -> Any:
    return arith.amount(re.search(arith.AMOUNT, said, re.IGNORECASE).group())  # type: ignore[union-attr]


def _whole(text: str) -> str:
    """"커피 만원" as "커피 1만원"."""
    return re.sub(r"(?<![\d가-힣])(만|천|백)(?=\s?원)", r"1\1", re.sub(r"(?<=[가-힣]) (만|천)\s?(\d)", r" 1\1\2", text))


def _payers(text: str) -> Tuple[List[Tuple[str, Any]], str]:
    """([who, what they paid], ...) in the order said, one for each person, and what is left of the text."""
    ko = re.search("[가-힣]", text) is not None
    out: List[Tuple[str, Any]] = []
    spans: List[Tuple[int, int]] = []
    for pat, paid in ((_PAID_KO if ko else _PAID_EN, True), (_NONE_KO if ko else _NONE_EN, False)):
        for m in pat.finditer(text):
            who = m.group("who") or m.groupdict().get("who2") or ""
            if _NOT_WHO.match(who) or any(a < m.end() and m.start() < b for a, b in spans):
                continue
            who = "나" if _ME.match(who) else "I" if who.lower() == "i" else who if who[:1].isupper() or ko else who.capitalize()
            out.append((who, _money(m.group("p")) if paid else 0))
            spans.append(m.span())
    left, last = "", 0
    for a, b in sorted(spans):
        left, last = left + text[last:a] + " ", b
    rows: List[Tuple[str, Any]] = []
    for who, v in out:
        k = next((k for k, x in enumerate(rows) if x[0] == who), None)
        if k is None:
            rows.append((who, v))
        else:
            rows[k] = (who, rows[k][1] + v)
    return rows, left + text[last:]


def _heads(text: str) -> Tuple[int, str]:
    m = _HEADS.search(text)
    if not m:
        return 0, text
    word = next(g for g in m.groups() if g).lower()
    return int(word) if word.isdigit() else _COUNT_KO.get(word) or _COUNT_EN.get(word, 0), text[:m.start()] + " " + text[m.end():]


def _named(text: str) -> Tuple[str, List[str]]:
    """"민지랑 준호랑 나랑 셋이 …" as "셋이 …", and the three of them."""
    m = _TOGETHER.search(text)
    if not m:
        return text, []
    who = ["나" if _ME.match(x) else x for x in re.split(r"(?:이랑|랑|하고|와|과|,)\s*", m.group()) if x.strip()]
    return text[:m.start()] + text[m.end():], who if len(set(who)) == len(who) else []


def _settling(text: str) -> Any:
    if not _SETTLES.search(text) and not (_HEADS.search(text) and re.search(r"냈|\bpaid\b", text)) or re.search(r"경비 정산|비용 정산|지출 정산", text):
        return None
    text, there = _named(text)
    people, left = _heads(_whole(text))
    left = _EVENT.sub(" ", left, count=1) if people else left
    # first: "셋이 여행 갔는데 내가 30만원" does not say that 셋 paid
    rows, left = _payers(left)
    if not rows or not any(v for _, v in rows):
        return None
    if there:
        if any(who not in there for who, _ in rows) or people != len(there):
            return None
        rows += [(who, 0) for who in there if who not in dict(rows)]
    ko = re.search("[가-힣]", text) is not None
    m = _SAID_TOTAL.search(left)
    total = _money(m.group("p")) if m else None
    if m:
        left = left[:m.start()] + " " + left[m.end():]
    if any(not _SETTLE_REST.match(w) for w in re.findall(r"[^\W_]+", left)) or people > MAX_PEOPLE or people and people < len(rows):
        return None
    if total is not None and total != sum(v for _, v in rows):
        return None
    more = max(0, people - len(rows))
    if len(rows) + more < 2:
        return None
    rest = ["나머지 한 명"] if ko and more == 1 else ["the other one"] if more == 1 else [f"나머지 {k}번" if ko else f"person {len(rows) + k}" for k in range(1, more + 1)]
    items = [lists.Item(who, a=v) for who, v in [*rows, *((x, 0) for x in rest)]]
    options = {"currency": "USD"} if re.search(r"\$|\bdollars?\b|달러", text, re.IGNORECASE) else {}
    _log.info("%d people settle, %d of them paid nothing", len(items), sum(not v for _, v in rows) + more)
    return lists.Read(lists.SPLIT, items, options, [])


def _spending(text: str) -> Any:
    m = _SPENT_HEAD.match(_whole(text))
    body = (m.group("body") or m.group("en")) if m else ""
    items, at = [], 0
    while body and at < len(body):
        got = _PAIR.match(body, at)
        if got is None or got.end() <= at:
            return None
        items.append(lists.Item(" ".join(got.group("name").split()), a=_money(got.group("p"))))
        at = got.end()
    names = [x.name for x in items]
    if len(items) < 2 or len(set(names)) < len(names) or any(x.a < 100 for x in items) and "$" not in body:
        return None
    return lists.Read(lists.SPENT, items, {}, [])


def first(text: str) -> Any:
    """The list a message that talks begins, as lists.Read; None for any other."""
    if len(text) > MAX_CHARS or not re.search(r"\d|만\s?원|천\s?원", text):
        return None
    try:
        return _settling(text) or _spending(text)
    except arith.ParseError:
        return None


# --- the schedule there is ---------------------------------------------------------------------------------------------------------
_SPAN = (r"(?:(?<!\d)\d{1,3}\s?(?:일간?|주일?|주간|days?|weeks?)|하루|이틀|사흘|나흘|닷새|엿새|열흘|보름|일주일|한 ?주|두 ?주|(?:a|one|two|three|four|five) (?:days?|weeks?))")
_CLAUSES = lazy(r"((?:줄이|늘리|추가하|추가 ?해 ?주|넣|빼|삭제하|지우|없애|제거하|끝냈|완료했|완료하|샀)고)[\s,]+|\s*,\s*(?:and\s+)?(?=[a-z가-힣])|\s+(?:그리고|and(?: then)?)\s+", re.IGNORECASE)
_PUT = r"(?:\s*(?:을|를|도|만)?\s*(?:새로\s*|더\s*)?(?:추가|넣어|넣고|끼워|잡아|해|들어가|진행|하자|할게)\s?(?:해|하고|줘|주세요|하자|할게)*(?:줘|주세요)?)?"
_AFTER = lazy(rf"^\W*(?P<at>.{{1,30}}?)(?:이|가|을|를|은|는)?\s*(?:끝나면|끝나고|끝난 ?(?:뒤|후|다음)에?|마치면|마치고|다음에?|뒤에?|후에?)\s*(?:바로\s*|곧바로\s*|이어서\s*)?(?P<new>[^\d,]{{1,20}}?)(?:을|를|은|는)?\s*(?P<span>{_SPAN}){_PUT}{_ENDS}"
              rf"|^\W*(?:add|put|insert) (?:in )?(?:(?P<span2>{_SPAN}) of |an? )?(?P<new2>[a-z][a-z ]{{1,20}}?)(?: \(?(?:for )?(?P<span3>{_SPAN})\)?)? (?:right )?after (?:the )?(?P<at2>[a-z][a-z ]{{1,20}}?){_ENDS}", re.IGNORECASE)
_BETWEEN = lazy(rf"^\W*(?P<at>.{{1,20}}?)(?:이랑|랑|하고|과|와|,)\s*(?P<to>.{{1,20}}?)\s*(?:사이|중간)(?:에|에다)?\s*(?P<new>[^\d,]{{1,20}}?)(?:을|를|은|는)?\s*(?P<span>{_SPAN}){_PUT}{_ENDS}"
                 rf"|^\W*(?:add|put|insert) (?:(?P<span2>{_SPAN}) of |an? )?(?P<new2>[^\d,]{{1,20}}?)(?: \(?(?:for )?(?P<span3>{_SPAN})\)?)? between (?:the )?(?P<at2>[^\d,]{{1,20}}?) and (?:the )?(?P<to2>[^\d,]{{1,20}}?){_ENDS}", re.IGNORECASE)
_AMID = lazy(rf"^\W*(?P<new>[^\d,]{{1,20}}?)(?:은|는|을|를)?\s*(?P<at>[^\d,\s]{{1,20}}?)(?:이랑|랑|하고|과|와)\s*(?:동시에|같이|함께|병행(?:해서)?|나란히)\s*(?:진행(?:해서|으로)?\s*)?(?P<span>{_SPAN}){_PUT}{_ENDS}"
             rf"|^\W*(?:add |run )?(?P<new2>[a-z][a-z ]{{1,20}}?)(?: (?:for|takes) (?P<span2>{_SPAN}))? (?:in parallel with|at the same time as|alongside) (?P<at2>[a-z]{{2,20}})(?: (?:for|takes) (?P<span3>{_SPAN}))?{_ENDS}", re.IGNORECASE)
_LONGER = lazy(rf"^\W*(?P<name>.{{1,20}}?)(?:은|는|을|를|기간을?)?\s*(?P<span>{_SPAN})\s*(?:만\s*|만큼\s*|정도\s*)?(?:더\s*)?(?P<way>줄|단축|늘|연장)(?:이고|여|리고|려|해|하고)?\s?(?:줘|주세요)?{_ENDS}"
               rf"|^\W*(?P<way2>cut|shorten|extend|lengthen) (?:the )?(?P<name2>[a-z ]{{1,20}}?) by (?P<span2>{_SPAN}){_ENDS}", re.IGNORECASE)
_APPEND = lazy(rf"^\W*(?P<new>[^\d,]{{1,20}}?)(?:을|를|은|는)?\s*(?P<span>{_SPAN})(?:을|를|도)?\s*(?:새로\s*|더\s*)?(?:추가|넣|붙)(?:어|여|하고|고|해)?\s?(?:줘|주세요)?{_ENDS}"
               rf"|^\W*add (?:(?P<span2>{_SPAN}) of (?P<new2>[a-z ]{{2,20}}?)|(?P<new3>[a-z ]{{2,20}}?) (?:for )?(?P<span3>{_SPAN})){_ENDS}", re.IGNORECASE)
_TAKE = lazy(rf"^\W*(?P<name>.{{1,20}}?)(?:은|는|을|를|도)?\s*(?:빼|지우|지워|삭제하?|없애|제거하?)(?:고|해)?\s?(?:줘|주세요)?{_ENDS}|^\W*(?:remove|drop|take out|delete) (?:the )?(?P<name2>[a-z ]{{2,20}}?){_ENDS}", re.IGNORECASE)
_WHOLE_STAGE = lazy(rf"^\W*(?P<name>.{{1,20}}?)(?:은|는|이|가)?\s*(?:언제(?:부터)?|며칠(?:부터)?)\s*(?:시작(?:해서|하고)?\s*)?(?:언제|며칠)?(?:까지)?(?:야|이야|지|예요|인가요|끝나|해|하지)?[\s?？.!]*$"
                    r"|^\W*(?:when is|from when to when is|what are the dates (?:of|for)) (?:the )?(?P<name2>[a-z ]{2,20}?)[\s?.]*$", re.IGNORECASE)
_SHARED = lazy(rf"^\W*(?P<name>.{{1,20}}?)(?:은|는|을|를|이|가)?\s*(?P<k>\d{{1,2}}|두|세|네|둘|셋|넷)\s?(?:명|사람)?(?:이서|이|으로)?\s*(?:나눠서?|같이|함께|붙어서|동시에)?\s*(?:하면|맡으면|붙으면|진행하면|작업하면|투입하면)(?:은|는)?\s*(?:언제|어떻게|며칠|얼마)?[가-힣 ]{{0,8}}[\s?？.!]*$"
               r"|^\W*(?:what )?if (?P<k2>\d{1,2}|two|three|four) people (?:split|share|do|work on) (?:the )?(?P<name2>[a-z ]{2,20}?)[\s?.]*$", re.IGNORECASE)


class _Change(NamedTuple):
    items: List[Tuple[int, str]]
    claims: List[Claim]


def _days(said: str, weekdays: bool) -> int:
    from . import schedule
    said = said.replace("일주일", "1주").replace("한 주", "1주").replace("한주", "1주").replace("두주", "2주").replace("두 주", "2주")
    return schedule._span(said.lower(), weekdays) or 0


def _stage(said: Optional[str], items: Sequence[Tuple[int, str]]) -> Optional[Tuple[int, str]]:
    said = " ".join((said or "").lower().split())
    said = re.sub(r"(?: (?:기간|단계|일정|작업)|\s?stage)$", "", said)
    return next((x for x in items if x[1].lower() == said), None)


def _got(m: "re.Match[str]", key: str) -> str:
    return next((g for k, g in m.groupdict().items() if g and re.fullmatch(key + r"\d?", k)), "")


def _replan(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    """Every clause as one change of the stages, all in one correction."""
    skill, p = job.skill, job.skill.name + "."
    skill._seen(job.state)
    items, claims, new = list(skill.items), {}, listing.next_item(job)
    begun = new
    told = [text] if _BETWEEN.match(text) else re.split(r"\n", _CLAUSES.sub(lambda m: (m.group(1) or "") + "\n", text))   # "between A and B"
    for clause in [x for x in told if x.strip()]:
        m = _AFTER.match(clause)
        at = _stage(_got(m, "at"), items) if m else None
        beside = None
        if at is None:
            m = _BETWEEN.match(clause)
            one, two = (_stage(_got(m, "at"), items), _stage(_got(m, "to"), items)) if m else (None, None)
            if one is not None and two is not None:
                if abs(items.index(one) - items.index(two)) != 1:   # what stands between them already is not said
                    return None
                at = min(one, two, key=items.index)
        if at is None:
            m = _AMID.match(clause)
            at = beside = _stage(_got(m, "at"), items) if m else None
        if at is not None and m is not None:
            name, spot = " ".join(_got(m, "new").split()), items.index(at) + 1
        else:
            m = _LONGER.match(clause)
            old = _stage(_got(m, "name"), items) if m else None
            if old is not None and m is not None:
                cid = f"{p}d{old[0]}"
                now = claims[cid].value if cid in claims else job.state.get(cid).value
                by = _days(_got(m, "span"), skill._weekdays)
                to = now - by if re.match(r"줄|단축|cut|short", _got(m, "way")) else now + by
                if not by or to <= 0:
                    return None
                claims[cid] = Claim(cid, ASSUMPTION, to, label=job.state.get(cid).label if job.state.get(cid) else f"{old[1]} 기간")
                continue
            m = _TAKE.match(clause)
            old = _stage(_got(m, "name"), items) if m else None
            if old is not None and len(items) > 1:
                items.remove(old)
                continue
            m = _APPEND.match(clause)
            if m is None:
                return None
            name, spot = " ".join(_got(m, "new").split()), len(items)
            front = re.match(r"(.+?)\s*(?:앞|전|이전)에\s+(\S.*)$", name)   # "제작 앞에 도장 2일"
            stage = _stage(front.group(1), items) if front else None
            if front and stage is not None:
                name, spot = front.group(2), items.index(stage)
        span = _days(_got(m, "span"), skill._weekdays) if m else 0
        held = _stage(name, items)
        if not span or not name or held is not None and beside is None or len(items) >= lists.MAX_ITEMS or "," in name:
            return None
        if held is not None:   # a stage there is, run beside another
            if items.index(held) < items.index(at):   # type: ignore[arg-type]
                return None
            i = held[0]
            claims[f"{p}d{i}"] = Claim(f"{p}d{i}", ASSUMPTION, span, label=job.state.get(f"{p}d{i}").label if job.state.get(f"{p}d{i}") else name)
        else:
            i, new = new, new + 1
            items.insert(spot, (i, name))
            for c in lists.item_claims(lists.Item(name, d=span), skill.name, i, f"req.{n}", a.lang, skill.kind):
                claims[c.id] = c
        if beside is not None:
            say = inquiry._Words(a.lang)
            claims[f"{p}with{i}"] = Claim(f"{p}with{i}", CONSTRAINT, beside[1], label=say(f"{name} 함께 시작", f"{name} starts with"))
    if items == skill.items and new == begun:
        return None   # days alone are read by goa.listfollow
    _log.info("req.%d puts %s into the schedule", n, [x for i, x in items if i >= begun])
    return listing._commit(a, text, n, job, items, list(claims.values()))


def _plan(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    say, skill, p = inquiry._Words(a.lang), job.skill, job.skill.name + "."
    m = _WHOLE_STAGE.match(text)
    at = _stage(_got(m, "name"), skill.items) if m else None
    if at is not None:
        state = inquiry.done(job)
        b, e, d = (state.get(f"{p}{f}{at[0]}") for f in "bed")
        if b is None or e is None or not b.value:
            return None
        return notes.tell(a, text, n, "list", say(f"{i18n.josa(at[1], '은/는')} {b.value}부터 {e.value}까지 {i18n.number(d.value)}일입니다.", f"{at[1][:1].upper() + at[1][1:]} runs from {b.value} to {e.value}, {i18n.number(d.value)} days."), job.ref)
    m = _SHARED.match(text)
    at = _stage(_got(m, "name"), skill.items) if m else None
    if at is not None and m is not None:
        word = _got(m, "k").lower()
        k = int(word) if word.isdigit() else _COUNT_KO.get(word) or _COUNT_EN.get(word, 0)
        c = job.state.get(f"{p}d{at[0]}")
        if c is None or k < 2:
            return None
        days = max(1, -(-c.value // k))
        made = Claim(c.id, ASSUMPTION, days, label=c.label)
        now, then = inquiry.done(job).get(p + "end"), limits._trial(skill, job.state, [made], None).get(p + "end")
        if now is None or then is None:
            return None
        from . import offers
        offers.put(skill.name, job.ref, [(c.id, days)])
        return notes.tell(a, text, n, "list", say(f"{k}명이 똑같이 나눠 하면 {i18n.josa(at[1], '은/는')} {i18n.number(c.value)}일에서 {i18n.number(days)}일로 줄고, 전체 일정은 {now.value} 대신 {then.value}에 끝납니다. 가정한 계산이라 저장된 값은 그대로입니다. 적용하려면 ‘그걸로 해줘’라고 보내 주세요.",
                                                  f"Shared evenly by {k}, {at[1]} takes {i18n.number(days)} days instead of {i18n.number(c.value)}, and the schedule ends on {then.value} instead of {now.value}. Nothing stored was changed; say “use that” to apply it."), job.ref)
    return None if re.search(r"[?？]\s*$", text) else _replan(a, text, n, job)


# --- money of a list there is --------------------------------------------------------------------------------------------------
_BACK = lazy(r"^\W*(?P<name>[^\d,]{1,20}?)(?:비|값|요금)?(?:은|는|의)?\s*(?P<part>반|절반|(?P<pct>\d{1,3})\s?(?:%|퍼센트|프로)|(?P<sum>[\d,]+(?:만|천)?)\s?원)(?:은|는|만|을|를)?\s*(?:회사|친구|남편|아내|부모님|상대|거래처|[가-힣]{2,4})(?:에서|이|가|에게|한테)?\s*(?:대신\s*)?(?:내|부담|지원|돌려|환급|처리)[가-힣 ]{0,10}" + _ENDS
             + r"|^\W*(?:the company|my company|work|my friend) (?:pays|covers|pays for|reimburses) (?P<part2>half|(?P<pct2>\d{1,3})\s?%)(?: of)? (?:the )?(?P<name2>[a-z ]{2,20}?)" + _ENDS, re.IGNORECASE)


def _back(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    """"택시비 반은 회사가 내줘": what is left for the user is what counts."""
    m = _BACK.match(text)
    if not m:
        return None
    said = _got(m, "name").strip().lower()
    hit = next(((i, x) for i, x in job.skill.items if x.lower() in (said, said + "비")), None)
    c = job.state.get(f"{job.skill.name}.a{hit[0]}") if hit else None
    if c is None or type(c.value) not in (int, float):
        return None
    back = _money(m.group("sum")) if m.group("sum") else c.value * (int(_got(m, "pct")) if _got(m, "pct") else 50) / 100
    left = round(c.value - back, 2)
    if left < 0:
        return None
    left = int(left) if float(left).is_integer() else left
    a._notices.append(inquiry._Words(a.lang)(f"{hit[1]} {i18n.number(c.value)} 가운데 {i18n.number(c.value - left)}은 돌려받는 돈이라 뺐습니다.", f"{i18n.number(c.value - left)} of the {i18n.number(c.value)} is not yours to pay, so I took it out."))
    return listask._correct(a, text, n, job, [Claim(c.id, c.type, left, label=c.label)])


def _paid_too(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    """"철수도 커피 만원 냈어": one more who paid, or more from one who had."""
    rows, left = _payers(_whole(text))
    if not rows or re.search(r"[?？]", text) or any(not re.fullmatch(r"아|참|그리고|또|and|also|too|oh", w, re.IGNORECASE) for w in re.findall(r"[^\W_]+", left)):
        return None
    if not re.search(r"냈|썼|냄|결제|계산|긁|\bpaid|\bspent|\bput in|\bcovered|\bpay", text, re.IGNORECASE):
        return None
    items, claims, new = list(job.skill.items), [], listing.next_item(job)
    for who, v in rows:
        at = next(((i, x) for i, x in items if x.lower() == who.lower()), None)
        if at is not None:
            c = job.state.get(f"{job.skill.name}.a{at[0]}")
            if c is None or not v:
                return None
            claims.append(Claim(c.id, c.type, c.value + v, label=c.label))
            continue
        items.append((new, who))
        claims += lists.item_claims(lists.Item(who, a=v), job.skill.name, new, f"req.{n}", a.lang, job.skill.kind)
        new += 1
    if len(items) > lists.MAX_ITEMS:
        return None
    if items == job.skill.items:
        return listask._correct(a, text, n, job, claims)
    return listing._commit(a, text, n, job, items, claims)


_ADDED = lazy(r"^\W*(?P<ko>[^?？]{3,120}?)\s*(?:도|을|를)?\s*(?:더\s*)?(?:추가|넣어|더해)(?:해)?\s?(?:줘|주세요|둬|줄래)?[\s.!]*$|^\W*(?:please )?(?:add|put in|include) (?P<en>[^?]{3,120}?)[\s.!]*$", re.IGNORECASE)
_WITH = lazy(r"(?<=[원\d가-힣])(?:이랑|랑|하고|과|와)\s+|\s*,(?!\d)\s*(?:and\s+)?|\s+(?:및|그리고|and)\s+", re.IGNORECASE)


def _more_items(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    """"커피 4500원이랑 저녁 2만원 추가": two new amounts or more for a list of money spent."""
    m = _ADDED.match(text) if job.skill.kind == lists.SPENT else None
    parts = [x for x in _WITH.split(_whole(next(g for g in m.groups() if g))) if x.strip()] if m else []
    if len(parts) < 2:
        return None
    rows = [_PAIR.fullmatch(x.strip()) for x in parts]
    if not all(rows):
        return None
    named = [(r.group("name").strip(), _money(r.group("p"))) for r in rows if r is not None]
    have = {x.lower() for _, x in job.skill.items}
    if len({x.lower() for x, _ in named} | have) != len(named) + len(have) or len(named) + len(have) > lists.MAX_ITEMS:
        return None   # more of what is there is a change of that amount
    items, claims, new = list(job.skill.items), [], listing.next_item(job)
    for name, v in named:
        items.append((new, name))
        claims += lists.item_claims(lists.Item(name, a=v), job.skill.name, new, f"req.{n}", a.lang, job.skill.kind)
        new += 1
    return listing._commit(a, text, n, job, items, claims)


# --- two items side by side ----------------------------------------------------------------------------------------------------
_THAN = lazy(r"^\W*(?P<x>[^\d,]{1,20}?)(?:이|가|은|는)\s+(?P<y>[^\d,]{1,20}?)보다\s*(?:몇\s?\S{1,3}|얼마나|얼마)\s*(?:나\s*|만큼\s*|더\s*)*(?:적|많|비싸|비쌌|싸|쌌|길|짧|작|크|커|높|낮)[가-힣]{0,6}[\s?？.]*$"
             r"|^\W*how (?:much|many) (?:more|fewer|less|cheaper|longer|shorter)(?: \w+)? (?:is|are|does|do) (?:the )?(?P<x2>[a-z ]{2,20}?) (?:cost )?than (?:the )?(?P<y2>[a-z ]{2,20}?)[\s?.]*$", re.IGNORECASE)


def _than(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    """"노트가 볼펜보다 몇 개 적어?": the difference of two items of one list."""
    m = _THAN.match(text)
    if not m or job.skill.kind == lists.PLAN:
        return None
    x, y = (_stage(_got(m, k), job.skill.items) for k in "xy")
    amounts = {name: v for _, name, v in job.skill.amounts(inquiry.done(job))}
    if x is None or y is None or x == y or not all(type(amounts.get(k[1])) in (int, float) for k in (x, y)):
        return None
    v, w = amounts[x[1]], amounts[y[1]]
    unit = job.state.get(f"{job.skill.name}.y{x[0]}")
    shown = [i18n.number(round(k, 2)) + (str(unit.value) if unit is not None and unit.value else "") for k in (abs(v - w), v, w)]
    if v == w:
        return notes.tell(a, text, n, "list", inquiry._Words(a.lang)(f"{i18n.josa(x[1], '와/과')} {i18n.josa(y[1], '은/는')} {shown[1]}{i18n.josa(shown[1], '으로/로')[len(shown[1]):]} 같습니다.", f"{x[1]} and {y[1]} are the same: {shown[1]}."), job.ref)
    return notes.tell(a, text, n, "list", inquiry._Words(a.lang)(f"{i18n.josa(x[1], '이/가')} {y[1]}보다 {shown[0]} {'많습니다' if v > w else '적습니다'}({x[1]} {shown[1]}, {y[1]} {shown[2]}).", f"{x[1]} is {shown[0]} {'more' if v > w else 'less'} than {y[1]} ({shown[1]} and {shown[2]})."), job.ref)


# --- the to-dos -----------------------------------------------------------------------------------------------------------------
_TODO_ADD = lazy(rf"^\W*(?P<name>[^,]{{1,40}}?)(?:을|를|도)?\s*(?:추가|넣|적어)(?:하고|고|어|해)?\s?(?:줘|주세요|두고|둬)?{_ENDS}|^\W*add (?P<name2>.{{2,40}}?){_ENDS}", re.IGNORECASE)
_TODO_DONE = lazy(rf"^\W*(?P<name>[^,]{{1,40}}?)(?:은|는|을|를|도)?\s*(?:다\s*)?(?:끝냈|완료했|완료하|했|마쳤|완료)(?:고|어|음|다)?{_ENDS}|^\W*(?:mark )?(?P<name2>.{{2,40}}?) (?:is |as )?(?:done|finished){_ENDS}", re.IGNORECASE)


_DID = (r"(?:다\s*)?(?:끝냈|끝났|끝내|끝|완료했|완료하|완료|했|마쳤|마무리했|썼|보냈|샀|챙겼|처리했|다녀왔|올렸|만들었)")
_TODO_DID = lazy(rf"^\W*(?P<name>[^,]{{1,40}}?)(?:은|는|을|를|도)?\s*{_DID}(?:고|어요?|음|다|습니다|임)?{_ENDS}"
                 r"|^\W*(?:i (?:have |already )?)?(?:finished|completed|did|done with|wrote|written|sent|booked|bought|called|paid|packed|made|cleaned|fixed|read|submitted|prepared|reviewed)\s+(?P<name2>.{2,40}?)[\s.!]*$", re.IGNORECASE)
_AND_ALSO = lazy(r"(?<=[가-힣])(?:이랑|랑|하고|과|와)\s+|\s*(?:,|및|&)\s*|\s+and\s+(?=the\b|a\b|an\b|my\b)", re.IGNORECASE)


def _todo_clauses(text: str) -> List[str]:
    """"보고서 다 썼고 메일도 보냈어": one clause for each thing said, with an ending of its own."""
    from . import together
    out: List[str] = []
    for x in together.split(text):
        out += [y.strip() for y in _CLAUSES.sub(lambda m: (m.group(1) or "") + "\n", x).split("\n") if y.strip()]
    return out


def _todo_changes(a: "Agent", text: str, n: int) -> Optional[Tuple[List[Claim], List[str], List[str]]]:
    """What a message of two changes or more does to the to-dos: the claims it makes, the ones it takes out, and how to say so.
    "뭐 남았지?" after them asks for the list every such answer ends in."""
    state = a._held("main")[1]
    if not todo._items(state):
        return None
    clauses = _todo_clauses(text)
    asked = len(clauses) > 1 and bool(todo._LIST.match(clauses[-1]))
    clauses = clauses[:-1] if asked else clauses
    if re.search(r"[?？]", "".join(clauses)):
        return None
    say, claims, drop = inquiry._Words(a.lang), [], []
    have = {str(c.value).lower() for c in todo._items(state)}
    done: List[str] = []
    for k, clause in enumerate(clauses, 1):
        for kind, pat in (("drop", _TAKE), ("done", _TODO_DONE), ("done", _TODO_DID), ("add", _TODO_ADD)):
            m = pat.match(clause)
            name = _got(m, "name").strip() if m else ""
            names = [name] if kind != "add" and len(todo._find(state, name)) == 1 else [x for x in _AND_ALSO.split(name) if x.strip()]
            hits = [todo._find(state, x) for x in names] if name and kind != "add" else []
            if not name or kind != "add" and (any(len(h) != 1 for h in hits) or len({h[0].id for h in hits}) != len(hits)) or kind == "add" and name.lower() in have:
                continue
            if kind == "add":
                claims.append(Claim(f"{todo.PREFIX}{n}_{k}", ASSUMPTION, name, label=say("할 일", "to do")))
                done.append(say(f"‘{name}’ 추가", f"added “{name}”"))
            for (c,) in hits:
                if kind == "drop":
                    drop += [cid for cid in (c.id, c.id + ".done", c.id + ".due") if state.get(cid) is not None]
                    done.append(say(f"‘{c.value}’ 삭제", f"took off “{c.value}”"))
                else:
                    claims.append(Claim(c.id + ".done", FINDING, True, depends_on=[c.id], label=say("완료", "done")))
                    done.append(say(f"‘{c.value}’ 완료", f"finished “{c.value}”"))
            break
        else:
            return None
    return (claims, drop, done) if len(done) > 1 or asked and done or len(done) == 1 and re.search(r"끝[\s.!]*$", text) else None


def _todos(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """"우유 사기 추가하고 메일 답장은 지워줘"."""
    got = _todo_changes(a, text, n)
    if got is None:
        return None
    (claims, drop, done), say, state = got, inquiry._Words(a.lang), a.repo.read_state("main")
    notes.put(state, [c.clone() for c in claims], drop)
    return notes.keep(a, text, n, "to-dos", say(f"할 일을 고쳤습니다: {', '.join(done)}. ", f"Changed the list: {', '.join(done)}. ") + todo._listed(state, say), claims, drop=drop, snap=True)


def reads(a: "Agent", text: str) -> bool:
    """Whether `text` changes the to-dos this conversation keeps, two or more at once."""
    said = " ".join(text.split())
    return bool(a.n and said) and len(said) <= 160 and _todo_changes(a, said, a.n + 1) is not None


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """What a message says of the lists there are; None when it is not one this module reads whole."""
    said = " ".join(text.split())
    if not said or len(said) > MAX_CHARS or not a.n:
        return None
    got = None
    if len(said) <= 160:
        jobs = sorted((j for j in a._jobs() if isinstance(j.skill, lists.ListSkill)), key=lambda j: -int(j.skill.name[4:]))
        a.n += 1
        for job in jobs:
            read = {lists.PLAN: _plan, lists.SPENT: _back, lists.SPLIT: _paid_too}.get(job.skill.kind)
            got = (read(a, said, a.n, job) if read is not None else None) or _than(a, said, a.n, job) or _more_items(a, said, a.n, job)
            if got is not None:
                return got
        got = _todos(a, said, a.n)
        if got is None:
            a.n -= 1
    return got


__all__ = ["answer", "first", "reads"]
