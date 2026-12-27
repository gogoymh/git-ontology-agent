"""Questions about the items of a list, and the changes that touch many of them at once.

    큰 순서로 정렬해줘 / 만원 넘는 항목만 / 상위 2개만 / 평균은? / 점심이 전체의 몇 %야? / 택시 빼고 합계는?
    점심, 커피, 저녁은 식비야 → 식비 합계는? / 모든 항목을 10% 올려줘 / 사과 3개 팔렸어

A question changes nothing: the order of the list and its items stay as they are, and only an answer is written. A
category is a Constraint claim beside its item (`list1.c2`), and its sum a claim that leans on those items alone. A change
of every item is one correction, so one undo takes it back."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, listkinds, lists, log, notes, settled
from .ontology import ASSUMPTION, CONSTRAINT, Claim, State
from .patterns import lazy
from .specskill import _tokens

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("listask")

_SORT = lazy(r"정렬|내림차순|오름차순|순(?:서)?(?:대로|으로|로)|순위|랭킹|등수|\bsort(?:ed)?\b|\border(?:ed)? by\b|\brank(?:ing|ed|s)?\b|\bin order\b")
_LOW_FIRST = lazy(r"오름차순|(?:작은|적은|(?<!비)싼|저렴한|낮은|짧은) ?(?:것|거|금액|순)|\b(?:ascending|smallest|lowest|cheapest|least|shortest)\b")
_BY_NAME = lazy(r"이름|가나다|알파벳|\b(?:by name|alphabetical)")
_OVER = (("<=", lazy(r"이하|\b(?:at most|no more than|up to)\b")), (">=", lazy(r"이상|\b(?:at least|no less than)\b")), ("<", lazy(r"미만|보다 ?(?:작|적|싼|낮|짧)|안 ?(?:넘|되)|(?:이|가)? ?못 ?(?:미치|되)|\b(?:under|below|less than|cheaper than|fewer than|lower than)\b")),
         (">", lazy(r"넘|초과|보다 ?(?:크|큰|많|비싸|비싼|높|길|긴)|\b(?:over|above|more than|greater than|exceed\w*|higher than)\b")))
_ITEMS = lazy(r"항목|품목|것|거|만 |만\W*$|사람|업체|과목|단계|뭐|무엇|어떤|누구|\b(?:items?|ones?|which|what|who|list|show|expenses?|stages?)\b")
_TOP = lazy(r"(?:상위|톱|탑|\btop\b|(?:제일|가장)\s*(?:큰|비싼|많은|높은)\s*(?:것|거|항목)?|\b(?:largest|biggest|highest|most expensive)\b)\s*(?P<n>\d{1,2})\s?(?:개|명|가지|위|items?)?|\b(?:the )?(?P<m>\d{1,2}) (?:largest|biggest|highest|most expensive)\b")
_BOTTOM = lazy(r"(?:하위|\bbottom\b|(?:제일|가장)\s*(?:작은|싼|적은|낮은)\s*(?:것|거|항목)?|\b(?:smallest|lowest|cheapest)\b)\s*(?P<n>\d{1,2})\s?(?:개|명|가지|위|items?)?|\b(?:the )?(?P<m>\d{1,2}) (?:smallest|lowest|cheapest)\b")
_MEAN = lazy(r"평균|\b(?:average|mean)\b")
_SHARE = lazy(r"비중|비율|차지|\bweights\b|(?:전체|총액|합계|총)(?:의|에서|중에?)?\s*(?:몇|얼마).{0,3}(?:%|퍼센트|프로)|몇 ?(?:%|퍼센트|프로)|\b(?:share|what percent(?:age)?|proportion|percentage)\b")
_TOGETHER = lazy(r"합치|합하|더하|합친|합한|합은|합쳐|합계|모두 얼마|\b(?:together|combined|sum|add up|in total|plus)\b")
_WITHOUT = lazy(r"빼고|빼면|제외|없으면|없이|뺀|말고|\b(?:without|except|excluding|leaving out|minus|not counting)\b")
_HOW_MANY = lazy(r"(?:총|모두|전부|전체|항목(?:은|이)?|품목(?:은|이)?|종류(?:는|가)?|다)\s*(?:해서|합쳐서?)?\s*몇\s?(?:개|건|가지|명|종류|곳|줄|과목|대)|몇\s?(?:개|건|가지|명|종류|곳)\s*(?:야|있|이야|인가|이지|예요|\?)|항목 ?(?:수|개수)|\bhow many (?:items?|things|entries|are there|people|stages|lines|expenses)\b")
_QUANTITY = lazy(r"수량|몇\s?(?:대|장|권|병|잔|박스|세트|벌|통|팩)|\b(?:quantity|units|pieces)\b")
_TIMES = lazy(r"몇 ?배|\bhow many times\b")
_VERSUS = lazy(r"중에?서?|보다|이랑|랑|하고|와|과|\b(?:or|than|vs|versus|between)\b")
_MORE = lazy(r"더|\b(?:more|bigger|larger|higher|cheaper|less|longer|shorter|better|lower|smaller)\b")
_SMALLER = lazy(r"싸|싼|저렴|작|적|낮|짧|\b(?:cheaper|less|smaller|lower|shorter|cheapest|smallest|lowest|least|worst|last)\b")
_BIGGEST = lazy(r"1 ?(?:등|위)|일 ?등|우승|이겼|이긴|이겨|이기고|앞서|당선|승자|최고|최다|(?:제일|가장|젤)\s*(?:좋|큰|크|비싼|비싸|많|높|잘|긴|길|나[은아])|\b(?:first|winner|won|win(?:s|ning)?|best|biggest|largest|highest|most expensive|costliest|longest|most|top)\b")
_SMALLEST = lazy(r"꼴찌|꼴등|최하위|최저|최소|(?:제일|가장|젤)\s*(?:싼|싸|저렴|작|적|낮|짧|못|나쁘|나쁜)|\b(?:last place|cheapest|smallest|lowest|least|shortest|worst|fewest)\b")
_NTH = lazy(r"(?<!\d)(?P<n>\d{1,2}) ?(?:등|위)(?!\w*까지)|(?P<ko>두|세|네|다섯) ?번째(?:로)?|\b(?P<en>second|third|fourth|fifth)\b(?: place)?")
_BY_CATEGORY = lazy(r"(?:분류|카테고리|종류|항목 ?종류|유형) ?별|(?:분류|카테고리)(?:를|로|는|가)? ?(?:나눠|묶|정리|뭐|보여|알려)|\b(?:by|per|each) (?:category|type|kind)\b|\bcategor(?:y|ies)\b")
_SUM = lazy(r"합계|총액|총합|얼마|모두|합은|다 해서|\b(?:total|sum|how much)\b")
_LEFT = lazy(r"남|재고|현황|\b(?:left|remain\w*|in stock|stock)\b")
_EVERY = lazy(r"(?:모든|전체|전)\s*(?:항목|품목|금액|가격|단가|점수|비용|값|상품|제품|것)|(?:항목|품목|금액|가격|단가|점수|비용)(?:을|를|은|들을?)?\s*(?:모두|전부|다|일괄|전체|각각)|^\W*(?:모두|전부|다|일괄(?:로|적으로)?)\s|\b(?:all|every|each)\b.{0,16}\b(?:items?|prices?|amounts?|scores?|expenses?|costs?|one)\b|\b(?:everything|all of (?:them|it))\b", re.IGNORECASE)
_UP = lazy(r"올려|올리|인상|늘려|늘리|증가|더해|추가|\b(?:raise|increase|up|add|bump|more)\b")
_DOWN = lazy(r"내려|내리|낮춰|낮추|인하|줄여|줄이|할인|깎|빼|감소|\b(?:lower|decrease|down|cut|reduce|discount|less|subtract)\b")
_OUT = lazy(r"팔렸|팔았|팔려|팔림|판매|나갔|나감|출고|썼|사용했|소진|버렸|폐기|빠졌|없어졌|줄었|취소|\b(?:sold|used|shipped|gave|gone|lost|threw|sell|remove)\b")
_IN = lazy(r"들어왔|들어옴|입고|샀|사 ?왔|매입|구매했|채웠|채워|받았|추가|더 ?(?:왔|생겼)|늘었|반품|나왔|\b(?:received|restock\w*|bought|arrived|got|add(?:ed)?|came in|returned)\b")
# what is left of a question once the names and what it asks for are taken out
_PLAIN = lazy(r"[?？!.,~‘’“”\"'()]|(?<![가-힣])(?:그럼|그러면|그리고|혹시|좀|이|그|저|내|우리|지금|현재|여기서?|거기서?|제일|가장|젤|전체|총|모두|전부|다|각각|얼마나?|몇|뭐|무엇|무슨|어느|어떤|어디|누구|누가|언제|항목들?|품목들?|목록|리스트|금액|가격|비용|점수|표|수량|단가|기간|값|것|거|쪽|사람|업체|곳|과목|단계|순서|순|중|개|명|가지|원|점|일|대|건|큰|작은|높은|낮은|싼|비싼|많은|적은)(?:은|는|이|가|을|를|의|에|에서|에는|도|만|로|으로|대로|들|중에?서?|씩|이야|야|인가요?|이에요|예요|인지|일까요?|이지|죠)*(?=\s|$)"
              r"|(?<![가-힣])(?:알려|보여|말해|정렬|계산|골라|뽑아|찾아|정리|나열)(?:해)?\s?(?:줘|주세요|줄래|봐|달라)?(?:요)?(?=\s|$)|(?<![가-힣])(?:이야|야|인가요?|이에요|예요|입니까|인지|돼|되나요?|나와|나오나|할까)(?:요)?(?=\s|$)"
              r"|\b(?:the|a|an|is|are|was|were|of|in|on|for|to|by|with|and|or|me|my|it|its|what|which|who|how|much|many|show|tell|give|list|items?|ones?|amounts?|values?|prices?|costs?|total|do|does|please|only|just|all|that|there|than|have|has|i|we|at|be|would|if|s)\b", re.IGNORECASE)
_JOSA = lazy(r"(?:이랑|랑|하고|으로|에서|이나|까지|부터|은|는|가|을|를|의|와|과|도|만|로|나)$")   # "이" is as often the end of the word: "떡볶이"


class Row(NamedTuple):
    cid: str
    name: str
    value: Any


class _Ask(NamedTuple):
    """One question about one list, with what it names."""
    a: "Agent"
    t: str
    text: str
    n: int
    job: "inquiry.Job"
    state: State
    rows: List[Row]                # the items it is about: all, or those of the category it names
    said: List[Row]                # the items it names, in the order said
    category: str
    left: str                      # `t` with those names blanked
    say: "inquiry._Words"

    def tell(self, ko: str, en: str) -> List["Answer"]:
        return notes.tell(self.a, self.text, self.n, "list", self.say(ko, en), self.job.ref)

    def shown(self, v: Any) -> str:
        return i18n.number(v) + self.job.skill.unit

    def each(self, rows: Sequence[Row]) -> str:
        return "\n".join(f"{k}. {r.name}: {self.shown(r.value)}" for k, r in enumerate(rows, 1))

    @property
    def scope(self) -> str:
        return self.category + " " if self.category else ""


def _named(t: str, rows: Sequence[Row]) -> Tuple[List[Row], str]:
    """The items `t` names, in the order said, and `t` without them."""
    out: List[Tuple[int, Row]] = []
    for r in sorted(rows, key=lambda r: -len(r.name)):
        for name in dict.fromkeys((r.name.lower(), lists._singular(r.name.lower()))):
            edge = (r"(?<![a-z0-9])", r"(?:s)?(?![a-z0-9])") if name.isascii() else (r"(?<![가-힣])", r"")
            m = re.search(edge[0] + re.escape(name) + edge[1], t)
            if m:
                out.append((m.start(), r))
                t = t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]
                break
    return [r for _, r in sorted(out, key=lambda x: x[0])], t


def _strangers(left: str, job: "inquiry.Job", *known: Any) -> List[str]:
    """Words of a question that name nothing it could be about: "떡볶이" in "떡볶이 비중은?"."""
    for pat in known:  # with the ending of the word it is in: "남" of "남았어"
        spans = [m.span() for m in pat.finditer(left)]
        for a, b in reversed(spans):
            left = left[:a] + " " + (re.sub(r"^[가-힣]+", "", left[b:]) if a < b and "가" <= left[b - 1] <= "힣" else left[b:])
    for w in [*lists._TRIGGERS[job.skill.kind], *job.skill._TITLE_WORDS]:
        left = re.sub(re.escape(w.lower()) + r"(?:은|는|이|가|을|를|의|에서|에)?(?=\s|$|\W)", " ", left)
    left = re.sub(r"[₩$]?\d[\d,.]*\s?[가-힣%a-z]{0,3}", " ", left)
    left = _PLAIN.sub(" ", _PLAIN.sub(" ", left))
    words = [_JOSA.sub("", w) for w in re.findall(r"[^\W\d_]+", left)]
    return [w for w in words if len(w) > 1 and not _PLAIN.fullmatch(w)]


def answer(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """The answer to a question about the items of a list, or None. `jobs` are the lists `t` can mean, the likeliest first."""
    if len(t) > 160 or inquiry._WHY.search(t) or re.search(r"[=]|csv|엑셀|\btable\b", t):
        return None
    for job in jobs:
        state = inquiry.done(job)
        rows = [Row(*r) for r in job.skill.amounts(state) if type(r[2]) in (int, float)]
        if not rows:
            continue
        said, left = _named(t, rows)
        of = job.skill.categories()
        category = next((c for c in sorted(set(of.values()), key=len, reverse=True) if settled._at(c.lower(), left)), "")
        if category:
            left = left.replace(category.lower(), " ")
            number = {cid: i for i, cid in ((i, job.skill._amount_id(state, i)) for i, _ in job.skill.items)}
            rows = [r for r in rows if of.get(number.get(r.cid, 0)) == category]
        if job.skill.kind == listkinds.LEDGER and re.search(r"지출|쓴|나간|\b(?:spen[dt]\w*|expenses?)\b", left) and not re.search(r"총 ?지출", left):
            rows = [r for r in rows if not listkinds.income(r.name)]
        ask = _Ask(a, t, text, n, job, state, rows, said, category, left, inquiry._Words(a.lang))
        for read in (_grown, _ranked, _filtered, _groups, _shares, _times, _without, _combined, _mean, _count, _versus, _best, _stock):
            got = read(ask)
            if got is not None:
                _log.info("req.%d asks %s about %s", n, read.__name__.strip("_"), job.skill.name)
                return got
    return None


def _ranked(q: _Ask) -> Optional[List["Answer"]]:
    if q.job.skill.kind in (lists.PLAN,) and not _SORT.search(q.t):
        return None
    top, low = _TOP.search(q.left), _BOTTOM.search(q.left)
    if not (top or low or _SORT.search(q.left)) or settled.CHANGE.search(_SORT.sub(" ", q.left)) and not (top or low) or _strangers(q.left, q.job, _SORT, _LOW_FIRST, _BY_NAME, _TOP, _BOTTOM, _BIGGEST, _SMALLEST):
        return None
    small = bool(low or not top and _LOW_FIRST.search(q.left))
    if _BY_NAME.search(q.left):
        rows = sorted(q.rows, key=lambda r: r.name)
        return q.tell(f"{q.scope}항목을 이름 순서로 적었습니다. 저장된 순서는 그대로입니다.\n{q.each(rows)}", f"The items by name. The list itself keeps its order.\n{q.each(rows)}")
    rows = sorted(q.rows, key=lambda r: r.value if small else -r.value)
    m = top or low
    if m:
        k = int(m.group("n") or m.group("m"))
        if k < 1:
            return None
        less = q.say(f" 항목이 {len(rows)}개뿐이라 모두 적었습니다.", f" There are only {len(rows)}, so these are all of them.") if k > len(rows) else ""
        rows = rows[:k]
        return q.tell(f"{q.scope}{'하위' if small else '상위'} {k}개입니다.{less}\n{q.each(rows)}", f"The {'bottom' if small else 'top'} {k}.{less}\n{q.each(rows)}")
    return q.tell(f"{q.scope}항목을 {'작은' if small else '큰'} 순서로 적었습니다. 저장된 순서는 그대로입니다.\n{q.each(rows)}",
                  f"The items, {'smallest' if small else 'largest'} first. The list itself keeps its order.\n{q.each(rows)}")


_GROWN = lazy(r"증감|증가율|감소율|성장률|변화율|상승률|하락률|늘었|늘어|줄었|줄어|올랐|올라|내렸|떨어|\b(?:grow(?:th|n)?|grew|increased?|decreased?|r[io]se|fell|drop(?:ped)?|changed?|up|down)\b")
_EACH_TIME = lazy(r"전월|전달|지난 ?달|전년|전 ?분기|전주|전일|직전|(?:월|달|분기|주|연도|년|날) ?별|(?:매월|매달|다달이)|\b(?:month[- ](?:over|on|to)[- ]month|each month|monthly|previous|mom|year[- ]over[- ]year)\b")


def _grown(q: _Ask) -> Optional[List["Answer"]]:
    """"2월이 1월보다 몇 % 늘었어?", "전월 대비 증감률 보여줘": how much one amount is over the one it is set against."""
    if not _GROWN.search(q.t) or re.search(r"\d\s?(?:%|퍼센트|프로)", q.t):
        return None
    part = lambda new, old: f"{i18n.number(round((new - old) / abs(old) * 100, 1))}%"  # noqa: E731
    if len(q.said) == 2 and (_SHARE.search(q.t) or re.search(r"얼마나|%|퍼센트|프로|\b(?:how much|percent)\b", q.t)):
        base = re.search(r"(?P<b>\S+?)(?:보다|에 ?비해|대비|에서|하고 ?비교)|\b(?:from|than|over|against|compared (?:to|with)|since) (?:in )?(?P<e>\w+)", q.t)
        word = (base.group("b") or base.group("e") or "") if base else ""
        old = next((r for r in q.said if r.name.lower() in word or word and word in r.name.lower()), q.said[0])
        new = next(r for r in q.said if r is not old)
        if not old.value:
            return None
        up = new.value >= old.value
        size = part(new.value, old.value).lstrip("-")
        return q.tell(f"{i18n.josa(new.name, '은/는')} {old.name}보다 {size} {'늘었습니다' if up else '줄었습니다'}({q.shown(old.value)} → {q.shown(new.value)}).",
                      f"{new.name} is {size} {'up' if up else 'down'} on {old.name} ({q.shown(old.value)} → {q.shown(new.value)}).")
    if q.said or not _EACH_TIME.search(q.t) or len(q.rows) < 2 or any(not r.value for r in q.rows[:-1]) or re.search(r"\d", q.left):
        return None
    signed = lambda new, old: ("+" if new > old else "") + part(new, old)  # noqa: E731
    lines = "\n".join(f"- {y.name}: {q.shown(y.value)} ({signed(y.value, x.value)})" for x, y in zip(q.rows, q.rows[1:]))
    return q.tell(f"바로 앞과 견준 증감률입니다. 시작은 {q.rows[0].name} {q.shown(q.rows[0].value)}입니다.\n{lines}", f"The change from the one before, starting at {q.rows[0].name} {q.shown(q.rows[0].value)}.\n{lines}")


def _filtered(q: _Ask) -> Optional[List["Answer"]]:
    numbers = [x for x in _tokens(q.left) if x.value is not None]
    if len(numbers) != 1 or not _ITEMS.search(q.left) or settled.CHANGE.search(q.left):
        return None
    op = next((o for o, pat in _OVER if pat.search(q.left)), "")
    if not op or _strangers(q.left[:numbers[0].start] + " 1" + q.left[numbers[0].end:], q.job, *(p for _, p in _OVER), _ITEMS, lazy(r"(?:보여|있)\S*")):
        return None
    bound = numbers[0].value
    test = {"<=": lambda v: v <= bound, ">=": lambda v: v >= bound, "<": lambda v: v < bound, ">": lambda v: v > bound}[op]
    rows = [r for r in q.rows if test(r.value)]
    ko = {"<=": "이하인", ">=": "이상인", "<": "미만인", ">": "넘는"}[op]
    en = {"<=": "at most", ">=": "at least", "<": "under", ">": "over"}[op]
    b = q.shown(bound)
    lead = f"{i18n.josa(b, '을/를')} {ko}" if op == ">" else f"{b} {ko}"
    if not rows:
        return q.tell(f"{lead} 항목이 없습니다.", f"No item is {en} {b}.")
    whole = q.shown(sum(r.value for r in rows))
    return q.tell(f"{lead} 항목은 {len(rows)}개이고 합치면 {whole}입니다.\n{q.each(rows)}", f"{len(rows)} item{'s are' if len(rows) > 1 else ' is'} {en} {b}, {whole} together.\n{q.each(rows)}")


def _groups(q: _Ask) -> Optional[List["Answer"]]:
    of = q.job.skill.categories()
    if _BY_CATEGORY.search(q.t):
        if not of:
            first = q.rows[0].name
            return q.tell(f"아직 분류한 항목이 없습니다. ‘{i18n.josa(first, '은/는')} 식비야’처럼 알려 주시면 분류별로 합계를 냅니다.", f"No item has a category yet. Say “{first} is food” and I'll add them up by category.")
        lines, rest = [], [r.name for (i, _), r in zip(q.job.skill.items, q.rows) if i not in of] if not q.category else []
        for c in dict.fromkeys(of.values()):
            claim = q.state.get(lists.category_id(q.job.skill.name, c))
            names = ", ".join(x for i, x in q.job.skill.items if of.get(i) == c)
            lines.append(f"- {c}: {q.shown(claim.value)}({names})" if q.say.ko else f"- {c}: {q.shown(claim.value)} ({names})")
        if rest:
            lines.append(q.say(f"- 분류 없음: {', '.join(rest)}", f"- no category: {', '.join(rest)}"))
        return q.tell("분류별 합계입니다.\n" + "\n".join(lines), "The totals by category:\n" + "\n".join(lines))
    if q.category and not q.said and _SUM.search(q.left) and not _SHARE.search(q.left) and not _strangers(q.left, q.job, _SUM, _TOGETHER):
        claim = q.state.get(lists.category_id(q.job.skill.name, q.category))
        names = ", ".join(r.name for r in q.rows)
        return q.tell(f"{q.category} 합계는 {q.shown(claim.value)}입니다({names}).", f"The {q.category} total is {q.shown(claim.value)} ({names}).")
    if q.category and not q.said and re.search(r"뭐|무엇|어떤|항목|\bwhat\b|\bwhich\b|\bitems?\b", q.left) and not _strangers(q.left, q.job, lazy(r"있\S*|들어\S*|포함\S*")) and not _MEAN.search(q.left):
        if _BIGGEST.search(q.left) or _SMALLEST.search(q.left):
            return None
        return q.tell(f"{q.category} 항목입니다.\n{q.each(q.rows)}", f"The {q.category} items:\n{q.each(q.rows)}")
    return None


def _no_such(q: _Ask, *known: Any) -> Optional[List["Answer"]]:
    """For a question of one item that names none there is."""
    odd = _strangers(q.left, q.job, *known)
    if not odd or len(odd) > 2:
        return None
    names = ", ".join(r.name for r in q.rows)
    return q.tell(f"목록에 ‘{odd[0]}’ 항목이 없습니다. 지금 있는 항목은 {names}입니다.", f"There is no “{odd[0]}” on the list. It has {names}.")


def _basis(q: _Ask) -> str:
    return q.say(" 공급가액(할인과 부가세 전) 기준입니다.", " Before discount and VAT.") if q.job.skill.kind == lists.QUOTE else ""


def _shares(q: _Ask) -> Optional[List["Answer"]]:
    if not _SHARE.search(q.left) or settled.CHANGE.search(q.left) or len(re.findall(r"\d", q.left)) > 1 or re.search(r"할인|부가세|세율|저축|가중치|\b(?:discount|vat|tax|savings)\b", q.left):
        return None
    whole = sum(r.value for r in q.rows) if not q.category else sum(r.value for r in map(lambda x: Row(*x), q.job.skill.amounts(q.state)))
    about = q.said or (q.rows if q.category or q.job.skill.kind == listkinds.PORTFOLIO or re.search(r"각각|항목|모두|전부|별|\beach\b", q.left) else [])
    if not about:
        return _no_such(q, _SHARE, _TOGETHER)
    if whole <= 0 or any(r.value < 0 for r in q.rows) or _strangers(q.left, q.job, _SHARE, _TOGETHER, lazy(r"각각|항목별|별|\beach\b")):
        return None
    part = lambda v: f"{i18n.number(round(v / whole * 100, 1))}%"  # noqa: E731
    if q.category and not q.said:
        got = sum(r.value for r in about)
        return q.tell(f"{i18n.josa(q.category, '은/는')} 전체 {q.shown(whole)} 가운데 {q.shown(got)}으로 {part(got)}입니다.{_basis(q)}", f"{q.category} is {part(got)} of the total: {q.shown(got)} of {q.shown(whole)}.{_basis(q)}")
    rows = "\n".join(f"- {r.name}: {part(r.value)}({q.shown(r.value)})" if q.say.ko else f"- {r.name}: {part(r.value)} ({q.shown(r.value)})" for r in about)
    if len(about) == 1:
        r = about[0]
        return q.tell(f"{i18n.josa(r.name, '은/는')} 전체의 {part(r.value)}입니다({q.shown(whole)} 가운데 {q.shown(r.value)}).{_basis(q)}", f"{r.name} is {part(r.value)} of the total: {q.shown(r.value)} of {q.shown(whole)}.{_basis(q)}")
    both = q.say(f"\n합치면 {part(sum(r.value for r in about))}입니다.", f"\nTogether they are {part(sum(r.value for r in about))}.") if q.said else ""
    return q.tell(f"전체 {q.shown(whole)} 가운데 차지하는 비율입니다.{_basis(q)}\n{rows}{both}", f"The shares of {q.shown(whole)}.{_basis(q)}\n{rows}{both}")


def _times(q: _Ask) -> Optional[List["Answer"]]:
    if not _TIMES.search(q.left) or len(q.said) != 2:
        return None
    x, y = q.said
    if not y.value:
        return None
    k = i18n.number(round(x.value / y.value, 2))
    return q.tell(f"{i18n.josa(x.name, '은/는')} {y.name}의 {k}배입니다({q.shown(x.value)} ÷ {q.shown(y.value)}).", f"{x.name} is {k} times {y.name} ({q.shown(x.value)} ÷ {q.shown(y.value)}).")


def _without(q: _Ask) -> Optional[List["Answer"]]:
    if not _WITHOUT.search(q.left) or not (_SUM.search(q.left) or _MEAN.search(q.left) or re.search(r"[?？]\s*$", q.t)):
        return None
    if not q.said and not q.category:
        return _no_such(q, _WITHOUT, _SUM, _TOGETHER, _MEAN)
    skill = q.job.skill
    out = {r.cid for r in (q.said or q.rows)}
    gone = {i for i, _ in skill.items if skill._amount_id(q.state, i) in out}
    left = [(i, x) for i, x in skill.items if i not in gone]
    if not left or _strangers(q.left, q.job, _WITHOUT, _SUM, _TOGETHER, _MEAN):
        return None
    names = ", ".join(x for i, x in skill.items if i in gone)
    if _MEAN.search(q.left):
        rows = [r for r in map(lambda x: Row(*x), skill.amounts(q.state)) if r.cid not in out]
        value, what = round(sum(r.value for r in rows) / len(rows), 2), q.say("평균", "average")
    else:
        trial, cid = q.state.copy(), next((c for c in (f"{skill.name}.left", f"{skill.name}.mean" if skill.kind in (listkinds.GPA, listkinds.WEIGHTED) else "", f"{skill.name}.total") if c in skill.work), "")
        old = trial.get(skill.name + ".items")
        trial.put(Claim(old.id, CONSTRAINT, ", ".join(x for _, x in left), "probe", label=old.label, source_ref=f"{skill.kind}:{' '.join(str(i) for i, _ in left)}"))
        trial.invalidate([old.id])
        c = inquiry._finish(skill, trial).get(cid)
        if c is None or type(c.value) not in (int, float):
            return None
        value, what = c.value, c.label or cid
    return q.tell(f"{i18n.josa(names, '을/를')} 빼면 {i18n.josa(what, '은/는')} {q.shown(value) if skill.kind != listkinds.GPA else i18n.number(value)}입니다. 목록은 그대로 두었습니다.",
                  f"Without {names} the {what} is {q.shown(value) if skill.kind != listkinds.GPA else i18n.number(value)}. The list is unchanged.")


def _combined(q: _Ask) -> Optional[List["Answer"]]:
    if len(q.said) < 2 or not _TOGETHER.search(q.left) or settled.CHANGE.search(q.left) or q.job.skill.kind in (listkinds.GPA, listkinds.WEIGHTED, listkinds.CARD) \
            or _strangers(q.left, q.job, _TOGETHER, _SUM):
        return None
    sums = " + ".join(q.shown(r.value) for r in q.said)
    names = ", ".join(r.name for r in q.said)
    vat = q.say(" 할인과 부가세를 넣지 않은 금액입니다.", " Before discount and VAT.") if q.job.skill.kind == lists.QUOTE else ""
    return q.tell(f"{names} 합은 {q.shown(sum(r.value for r in q.said))}입니다({sums}).{vat}", f"{i18n.join([r.name for r in q.said], 'en')} come to {q.shown(sum(r.value for r in q.said))} ({sums}).{vat}")


def _mean(q: _Ask) -> Optional[List["Answer"]]:
    if not _MEAN.search(q.left) or settled.CHANGE.search(q.left) or re.search(r"\d", q.left):
        return None
    skill = q.job.skill
    if skill.kind in (listkinds.GPA, listkinds.WEIGHTED) or _strangers(q.left, q.job, _MEAN):
        return None
    rows = q.said or q.rows
    value = round(sum(r.value for r in rows) / len(rows), 2)
    of = q.say(f"{', '.join(r.name for r in rows)}의 ", f" of {i18n.join([r.name for r in rows], 'en')}") if q.said else ""
    return q.tell(f"{of}{q.scope}평균은 {q.shown(value)}입니다({len(rows)}개 항목).{_basis(q)}", f"The {q.scope}average{of} is {q.shown(value)}, over {len(rows)} items.{_basis(q)}")


def _count(q: _Ask) -> Optional[List["Answer"]]:
    skill = q.job.skill
    if skill.kind in (listkinds.STOCK, listkinds.VOTE) and not q.said and _HOW_MANY.search(q.t) and not re.search(r"항목|종류|가지|\bitems\b", q.t) and not _strangers(q.left, q.job, _HOW_MANY):
        whole = q.shown(sum(r.value for r in q.rows))
        return q.tell(f"모두 더하면 {whole}이고, 항목은 {len(q.rows)}가지입니다.", f"{whole} in all, over {len(q.rows)} items.")
    amounts = [q.state.get(f"{skill.name}.q{i}") for i, _ in skill.items]
    pieces = i18n.number(sum(c.value for c in amounts if c is not None)) if any(amounts) else ""
    if q.said or not (_HOW_MANY.search(q.t) or pieces and _QUANTITY.search(q.t) and re.search(r"전체|총|모두|합|전부|\b(?:total|all|how many)\b", q.t)) or settled.CHANGE.search(q.t) \
            or skill.kind in (listkinds.STOCK, listkinds.VOTE) and not re.search(r"항목|종류|가지|\bitems\b", q.t) or _strangers(q.left, q.job, _HOW_MANY, _QUANTITY, _TOGETHER, lazy(r"해서|있\S*|합\S*")):
        return None
    many = q.say(f"{q.scope}항목은 {len(q.rows)}개입니다", f"There {'is 1 item' if len(q.rows) == 1 else f'are {len(q.rows)} items'}")
    return q.tell(f"{many}." if not pieces else f"수량을 모두 더하면 {pieces}개이고, 품목은 {len(q.rows)}가지입니다.", f"{many}." if not pieces else f"{pieces} pieces in all, of {len(q.rows)} items.")


def _versus(q: _Ask) -> Optional[List["Answer"]]:
    if len(q.said) != 2 or not (_MORE.search(q.left) or _BIGGEST.search(q.left) or _SMALLEST.search(q.left)) or not _VERSUS.search(q.left) or settled.CHANGE.search(q.left):
        return None
    if not (re.search(r"뭐|무엇|어느|누가|누구|어디|얼마|[?？]|\b(?:which|what|who|is)\b", q.t)):
        return None
    x, y = q.said
    if x.value == y.value:
        return q.tell(f"{i18n.josa(x.name, '과/와')} {y.name} 모두 {q.shown(x.value)}로 같습니다.", f"{x.name} and {y.name} are the same: {q.shown(x.value)}.")
    small = bool(_SMALLER.search(q.left))
    win = min(q.said, key=lambda r: r.value) if small else max(q.said, key=lambda r: r.value)
    lose = y if win is x else x
    by = q.shown(abs(x.value - y.value))
    return q.tell(f"{i18n.josa(win.name, '이/가')} {q.shown(win.value)}로 {lose.name}({q.shown(lose.value)})보다 {by} {'작습니다' if small else '큽니다'}.",
                  f"{win.name}: {q.shown(win.value)}, {by} {'less' if small else 'more'} than {lose.name} ({q.shown(lose.value)}).")


def _best(q: _Ask) -> Optional[List["Answer"]]:
    small = re.search(r"번째(?:로)? ?(?:싼|작은|적은|낮은|짧은|저렴한)", q.left)
    small, big, nth = small or _SMALLEST.search(q.left), _BIGGEST.search(q.left), _NTH.search(q.left)
    if not (small or big or nth) or q.said or settled.CHANGE.search(q.left) or q.job.skill.kind == lists.PLAN or not (inquiry._asks(q.t) or _ITEMS.search(q.t)):
        return None
    if _strangers(q.left, q.job, _SMALLEST, _BIGGEST, _NTH, _ITEMS, lazy(r"(?:비싼|비싸|큰|싼|작은|높은|낮은)\S*|(?<![가-힣])(?:달|요일|날|분기|해|주)(?=은|는|이|가|\W|$)|있(?:어|나|니|는지)\S*|\b(?:month|day|week|quarter|year)\b|(?:했|받|얻|한|된|인|였)\S*")):
        return None
    values = sorted({r.value for r in q.rows}, reverse=not small)
    k = int(nth.group("n") or 0) or {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "두": 2, "세": 3, "네": 4, "다섯": 5}.get(nth.group("en") or nth.group("ko") or "", 1) if nth else 1
    order = sorted((r.value for r in q.rows), reverse=not small)
    if k > len(order) or k < 1:
        return q.tell(f"항목이 {len(order)}개라 {k}번째는 없습니다.", f"There are only {len(order)} items.")
    value = order[k - 1] if k > 1 else values[0]
    names = [r.name for r in q.rows if r.value == value]
    tie = q.say(f" {len(names)}개가 같습니다.", f" {len(names)} are equal.") if len(names) > 1 else ""
    if k > 1:
        return q.tell(f"{k}위는 {', '.join(names)}이고 {q.shown(value)}입니다.{tie}", f"Number {k} is {i18n.join(names, 'en')} with {q.shown(value)}.{tie}")
    ranked = q.job.skill.kind in listkinds.KINDS and listkinds.KINDS[q.job.skill.kind].ranked
    lead_ko = ("꼴찌는" if small else "1위는") if ranked else f"{q.category + '에서 ' if q.category else ''}가장 {'작은' if small else '큰'} 항목은"
    lead_en = ("Last is" if small else "First is") if ranked else f"The {'smallest' if small else 'largest'} is"
    return q.tell(f"{lead_ko} {', '.join(names)}이고 {q.shown(value)}입니다.{tie}", f"{lead_en} {i18n.join(names, 'en')} with {q.shown(value)}.{tie}")


def _stock(q: _Ask) -> Optional[List["Answer"]]:
    if q.job.skill.kind != listkinds.STOCK or not _LEFT.search(q.t) or settled.CHANGE.search(q.left) or not inquiry._asks(q.t) and "?" not in q.t:
        return None
    rows = q.said or q.rows
    if not q.said and _strangers(q.left, q.job, _LEFT, lazy(r"(?:있|남|됐)\S*")):
        return _no_such(q, _LEFT)
    shown = ", ".join(f"{r.name} {q.shown(r.value)}" for r in rows)
    return q.tell(f"남은 재고는 {shown}입니다.", f"Left in stock: {shown}.")


# --- changes ------------------------------------------------------------------------------------------------------------------------
_CAT_KO = lazy(r"(?P<names>[^\d?？]{1,80}?)(?:은|는|도|을|를)\s+(?:모두\s+|다\s+|전부\s+)?(?P<cat>[가-힣a-z]{2,12}?)\s?(?:항목|분류|카테고리)?(?P<how>이야|야|이고|고|이며|입니다|이에요|예요|(?:으로|로)\s*(?:분류|묶|넣|처리|바꿔|해)[가-힣 ]*)(?=[\s,.!]|$)")
_CAT_EN = lazy(r"(?:^|,\s*(?:and\s+)?|\band\s+|;\s*)(?:please )?(?:(?P<names>[a-z][a-z ,]*?) (?:is|are|belongs? to|goes? (?:to|under)) (?:the )?(?P<cat>[a-z]{3,14})|(?:put|file|categorize|group) (?P<names2>[a-z][a-z ,]*?) (?:under|in|as|into) (?:the )?(?P<cat2>[a-z]{3,14}))(?= category|\s*[,.;!]|\s*$)", re.IGNORECASE)
_NO_CAT = lazy(r"뭐|무엇|얼마|누구|언제|어디|그대로|마지막|최고|최저|필수|제외|삭제|취소|정답|비밀|맞|아니|이미|별로|나중|다음|먼저|(?:not|wrong|right|there|expensive|cheap|missing|done|fine|good|great|nice|awesome|amazing|cool|smart|happy|tired|late|ok|okay|too|more|less|biggest|the)")


def categorize(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """"점심, 커피, 저녁은 식비야": each named item gets that category."""
    if "?" in t or "？" in t or len(t) > 200:
        return None
    pat = _CAT_EN if t.isascii() else _CAT_KO
    found = []
    for m in pat.finditer(t.strip()):
        g = m.groupdict()
        cat = g["cat"] or g.get("cat2") or ""
        if not _NO_CAT.fullmatch(cat) and not re.search(r"\d", cat):
            found.append((g["names"] or g.get("names2") or "", cat))
    if not found:
        return None
    for job in jobs:
        rows = [Row(str(i), x, 0) for i, x in job.skill.items]
        if job.skill.kind in (lists.PLAN, lists.SPLIT):
            continue
        claims: List[Claim] = []
        odd: List[str] = []
        for names, cat in found:
            said, left = _named(names, rows)
            odd += _strangers(re.sub(r"(?:이랑|랑|하고|와|과|및|그리고)(?=\s|,|$)|\band\b", " ", left), job)
            claims += [Claim(f"{job.skill.name}.c{r.cid}", CONSTRAINT, cat, label=f"{r.name} " + ("분류" if inquiry._Words(a.lang).ko else "category")) for r in said]
        if not claims and not (odd and {c for _, c in found} & {c.lower() for c in job.skill.categories().values()}):
            continue
        say = inquiry._Words(a.lang)
        if odd:
            names = ", ".join(x for _, x in job.skill.items)
            return notes.tell(a, text, n, "list", say(f"목록에 ‘{odd[0]}’ 항목이 없어 분류하지 않았습니다. 지금 있는 항목은 {names}입니다.", f"There is no “{odd[0]}” on the list, so I filed nothing. It has {names}."), job.ref)
        claims = list({c.id: c for c in claims}.values())
        _log.info("req.%d puts %d items of %s in a category", n, len(claims), job.skill.name)
        return _correct(a, text, n, job, claims)
    return None


def _correct(a: "Agent", text: str, n: int, job: "inquiry.Job", claims: List[Claim]) -> List["Answer"]:
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, claims, text, n, {})
    state = job.state.copy()
    for c in claims:  # a category there was none of adds a claim to what the list computes
        state.put(c.clone())
    a._relink([state])
    skill = next((s for s in a.skills if s.name == job.skill.name), job.skill)
    return a._correct_main(settled.Reading(skill, claims, []), text, n, bool(a.open_tasks()))


def _rounded(v: Any, like: Any) -> Any:
    out = float(Decimal(repr(float(v))).quantize(Decimal(1) if isinstance(like, int) else Decimal("0.01"), ROUND_HALF_UP))
    return int(out) if out.is_integer() else out


def every(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """"모든 항목을 10% 올려줘": one correction of every amount."""
    if not _EVERY.search(t) or inquiry.supposes(t) or re.search(r"[?？]", t) or _WITHOUT.search(t):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s?(?:%|퍼센트|프로|percent)", t)
    numbers = [x for x in _tokens(t) if x.value is not None]
    up, down = _UP.search(t), _DOWN.search(t)
    if len(numbers) != 1 or not (up or down):
        return None
    job = jobs[0]
    skill, amount = job.skill, numbers[0].value * (-1 if down and not re.search(r"올려|올리|인상|\braise|\bincrease", t) else 1)
    fields = "u" if skill.kind == lists.QUOTE else "d" if skill.kind == lists.PLAN else "g" if skill.kind in (listkinds.GPA, listkinds.WEIGHTED) else "ua"
    claims, refused = [], []
    for i, _ in skill.items:
        for f in fields:
            c = job.state.get(f"{skill.name}.{f}{i}")
            if c is None or type(c.value) not in (int, float):
                continue
            value = _rounded(Decimal(repr(float(c.value))) * (1 + Decimal(repr(float(amount))) / 100) if m else c.value + amount, c.value)
            why = skill._outside(c.id, value)
            if why:
                refused.append(skill._why(c.id, i18n.number(value), *why))
            claims.append(Claim(c.id, ASSUMPTION, value, label=c.label))
    if refused:
        return notes.tell(a, text, n, "list", " ".join([*refused[:2], inquiry._Words(a.lang)("그래서 아무것도 바꾸지 않았습니다.", "So I changed nothing.")]), job.ref)
    _log.info("req.%d changes %d amounts of %s at once", n, len(claims), skill.name)
    return _correct(a, text, n, job, claims) if claims else None


def moved(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """"사과 3개 팔렸어", "피자 3표 추가", "Sold 3 apples": an amount goes up or down by that many."""
    out, came = _OUT.search(t), _IN.search(t)
    if not (out or came) or re.search(r"[?？]|얼마|몇", t) or inquiry.supposes(t):
        return None
    say = inquiry._Words(a.lang)
    for job in jobs:
        skill = job.skill
        if skill.kind not in listkinds.KINDS or not listkinds.KINDS[skill.kind].moves:
            continue
        rows = [Row(*r) for r in skill.amounts(job.state)]
        claims, short = [], []
        parts = [p for p in re.split(r",(?!\d)|(?:그리고|\band\b)\s|(?<=\d[개표대병장권])(?:이랑|랑|하고|고|와|과)?\s(?=[^\s\d]+\s?\d)", t) if p.strip()]
        for part in parts:
            said, left = _named(part, rows)
            numbers = [x for x in _tokens(left) if x.value is not None]
            if not said and numbers and len(parts) == 1 and skill.kind == listkinds.STOCK and out:
                odd = _strangers(left, job, _OUT, _IN)
                if odd:
                    return notes.tell(a, text, n, "list", say(f"재고에 ‘{odd[0]}’ 항목이 없어 바꾸지 않았습니다. 지금 있는 항목은 {', '.join(r.name for r in rows)}입니다.", f"There is no “{odd[0]}” in stock, so I changed nothing. It has {', '.join(r.name for r in rows)}."), job.ref)
            if len(said) != 1 or len(numbers) != 1:
                claims = []
                break
            here = (_OUT.search(part), _IN.search(part))
            less = here[0] if any(here) else out
            r, by = said[0], numbers[0].value
            value = r.value - by if less else r.value + by
            if value < 0:
                short.append(say(f"{i18n.josa(r.name, '은/는')} {i18n.number(r.value)}개 남아 있어 {i18n.number(by)}개를 뺄 수 없습니다.", f"There are {i18n.number(r.value)} {r.name} left, so {i18n.number(by)} can't go out."))
            claims.append(Claim(r.cid, ASSUMPTION, value, label=job.state.get(r.cid).label))
        if short:
            return notes.tell(a, text, n, "list", " ".join([*short, say("바꾸지 않았습니다.", "I changed nothing.")]), job.ref)
        if claims:
            return _correct(a, text, n, job, claims)
    return None


# --- a list that is only asked about ---------------------------------------------------------------------------------------------------
_ONCE_KO = lazy(r"^(?P<body>.*\d[^,]*?)\s*(?:중에서|중에|중|가운데|에서)\s+(?P<q>(?:제일|가장|젤|뭐가|누가|어디가)[^\d]*)$")
_ONCE_EN = lazy(r"^(?:which|what|who)(?: one)? is (?:the )?(?P<q>[a-z ]+?)(?: of| among| out of)?\s*[:,]?\s+(?P<body>[a-z][^?]*\d[^?]*)\?*$|^(?P<body2>[a-z][^?]*\d[^?.]*)[,.:;]?\s+(?:which|what|who)(?: one)? is (?:the )?(?P<q2>[a-z ]+)\?*$", re.IGNORECASE)
_REMAINS = lazy(r"^(?P<body>.*\d[^,]*?)\s*(?:이면|면|인데|이고|일 ?때|이라면|라면|이야\.?|야\.?)\s*(?:한 ?달에\s*|매달\s*)?(?:얼마(?:나|가|를)?|돈이? ?얼마(?:나)?)\s*(?:남\S*|저축\S*|모\S*)(?:\s?\S{0,6})?\s*[?？]?$")
_REMAINS_EN = lazy(r"^(?:if\s+)?(?P<body>.*\d[^,]*?)[,.:;]?\s+how much (?:is|do i have|will i have|would be|remains|can i save)\s?(?:left(?: over)?)?\s*\?*$", re.IGNORECASE)


def once(text: str, lang: str) -> str:
    """The answer to a message that brings its own items: "A업체 120만원, B업체 98만원 중 제일 싼 곳은?"; "" for another one."""
    t = text.strip()
    if len(t) > 400 or not re.search(r"\d", t):
        return ""
    say, ko = inquiry._Words(lang), not t.isascii()
    m = (_REMAINS if ko else _REMAINS_EN).match(t)
    if m:
        rows = _bare(m.group("body"))
        came = [r for r in rows if listkinds.income(r.name)]
        went = [r for r in rows if r not in came]
        if came and went:
            i, o = sum(r.value for r in came), sum(r.value for r in went)
            left = i18n.number(abs(i - o))
            said = say(f"{left}원이 남습니다" if i >= o else f"{left}원이 모자랍니다", f"{left} is left" if i >= o else f"You are {left} short")
            return say(f"{said}(수입 {i18n.number(i)}원 − 지출 {i18n.number(o)}원).", f"{said} ({i18n.number(i)} in − {i18n.number(o)} out).")
    m = (_ONCE_KO if ko else _ONCE_EN).match(t)
    if not m:
        return ""
    g = m.groupdict()
    asks, rows = (g["q"] or g.get("q2") or "").lower(), _bare(g["body"] or g.get("body2") or "")
    small, big = _SMALLEST.search(asks) or re.search(r"더 ?(?:싸|싼|작|낮)|cheaper|lower", asks), _BIGGEST.search(asks) or re.search(r"더 ?(?:비싸|비싼|크|큰|높)|more expensive|higher|bigger", asks)
    if len(rows) < 2 or not (small or big):
        return ""
    value = (min if small else max)(r.value for r in rows)
    names = [r.name for r in rows if r.value == value]
    order = ", ".join(f"{r.name} {i18n.number(r.value)}" for r in sorted(rows, key=lambda r: r.value if small else -r.value))
    word = say("가장 작은 값은" if small else "가장 큰 값은", "The smallest is" if small else "The largest is")
    return say(f"{word} {', '.join(names)}의 {i18n.number(value)}입니다. 순서대로 {order}입니다.", f"{word} {i18n.join(names, 'en')}: {i18n.number(value)}. In order: {order}.")


def _bare(body: str) -> List[Row]:
    out = []
    for part in lists._PART.split(body):
        got = listkinds.entry(re.sub(r"^\s*(?:and|그리고)\s+", "", part or ""), listkinds.LEDGER, 0) if part and part.strip() else None
        if got is None:
            if part and part.strip():
                return []
            continue
        out.append(Row("", got[0], got[1]["a"]))
    return out


__all__ = ["answer", "categorize", "every", "moved", "once"]
