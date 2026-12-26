"""Changes and questions of a quote said the way people say them, written as the plain sentences GOA reads.

    수량별로 할인해줘. 30개 이상이면 5%, 50개 이상이면 10%  -> 수량이 30개 이상이면 할인 5%, 50개 이상이면 할인 10%
    수량은 25, 아니 27로                                 -> 수량은 27로
    the customer wants 25, not 20                        -> change the quantity to 25   (the one value that is 20)
    의자를 스툴로 바꿔줘. 개당 5만원                       -> 의자 이름을 스툴로 바꿔줘 / 스툴 단가를 50000원으로 바꿔줘
    단가가 20만원 넘는 거만 10% 할인해줘                   -> 책상만 10% 할인해줘

Only the whole of a sentence is rewritten, and only when the values there are settle what it means; anything else comes back
as it was sent. What the user wrote stays in the history as it is."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Tuple

from . import i18n, inquiry, lists, log, notes, plainsums
from .intake import Message, whole
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("reworded")
MAX_CHARS = 200
_WON = r"[₩$]?\d[\d,.]{0,15}\s?(?:억|천만|백만|십만|만|천)?(?:\s?\d{1,4}\s?천)?\s?(?:원|won|dollars?)?"
_PC = r"\s?(?:%|퍼센트|프로|percent)"
_CNT = r"\s?(?:개|대|장|권|명|병|벌|세트|박스|units?|pieces?|items?)"
_PLEASE = r"\s*(?:해 ?(?:줘|주세요|줄래요?)|부탁(?:해|드려요|합니다)|적용(?:해 ?(?:줘|주세요))?|바꿔 ?(?:줘|주세요)|할게|하자|이야|야|입니다)?\W*"

_TIER = rf"(?P<n>\d{{1,7}}){_CNT}\s*(?P<op>이상|부터|넘으면|초과)(?:은|는|이면|일 ?때|이고|면|시)?\s*(?:할인(?:율)?(?:을|은|이)?\s*)?(?P<p>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}(?:\s*(?:할인|씩|빼|깎아))?(?:해 ?(?:줘|주고|주세요))?"
_TIERS = lazy(rf"^\W*(?:(?:수량(?:별|에 ?따라|마다)(?:로|별)?|대량(?:으로)?|많이 ?(?:사면|살수록|주문하면))\s*(?:구매\s*|주문\s*)?(?:할인(?:율)?(?:을|은)?)?{_PLEASE}[\s:.,]*)?(?:{_TIER.replace('?P<n>', '').replace('?P<op>', '?:').replace('?P<p>', '')}[\s,.]*(?:그리고\s*)?){{1,6}}{_PLEASE}$")
_TIER_ONE = lazy(_TIER)
_BY_AMOUNT = lazy(r"수량|대량|많이|할인")
_TIER_EN = r"(?P<p>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|percent)(?: off| discount)?(?: (?:from|for|over|at|on|above|starting at|when (?:they|you|we) (?:buy|order)))? (?P<n>\d{1,7})(?:\+| ?or more)?(?: ?(?:units?|pieces?|items?))?(?: ?(?:or more|and up|and over|and above|upwards?))?"
_TIERS_EN = lazy(rf"^\W*(?:(?:please )?(?:give|apply|add|use|set)? ?(?:an? |the )?(?:volume|quantity|bulk|tiered) (?:discounts?|pricing)\W*)?(?:{_TIER_EN.replace('?P<p>', '').replace('?P<n>', '')}[\s,.;]*(?:and |then )?){{1,6}}\W*$")
_TIER_ONE_EN = lazy(_TIER_EN)

_RATHER = lazy(rf"(?P<a>\d[\d,.]{{0,12}}(?:\s?(?:만|천|억))?(?:{_CNT}|\s?원|{_PC})?)(?:으로|로)?\s*(?:,|\.\.+|…|-)\s*(?:아니[,.]?\s*(?:다|아니)?\s*|아 ?참[,.]?\s*|no[,.]? |i mean,? |sorry,? |actually,? |make that |wait,? )(?P<b>\d)", re.IGNORECASE)
_KEPT = lazy(r"^\W*(?P<do>[^?？]{2,60}\d[^?？]{0,12}?(?:으로|로))\s*(?:하고|바꾸고|변경하고|고치고),?\s*(?:나머지|[가-힣]{2,8}(?: [가-힣]{2,6})?)(?:은|는)\s*(?:그대로|유지)[가-힣 ]{0,12}\W*$|^\W*(?P<do2>[^?]{4,60}\d[^?]{0,12}?),? (?:and|but) (?:keep|leave) (?:the )?[a-z ]{3,24}?(?: (?:as (?:it is|is|they are)|the same|alone|unchanged))\W*$")
_NOT_OLD = lazy(rf"^\W*(?:(?:the )?(?:customer|client|buyer|boss|they|he|she|we|i)(?: (?:actually|really|now))? (?:wants?|needs?|said|says|asked for|ordered) |it(?:['’]s| is| was| should be| has to be) |that(?:['’]s| is| should be) |make (?:it|that) |i (?:meant|said) |should be )?(?P<new>{_WON})(?:{_CNT})?,? (?:and )?(?:not|instead of|rather than) (?P<old>{_WON})(?:{_CNT})?\W*$"
                rf"|^\W*(?:고객(?:이|님이)?\s*|손님이\s*)?(?P<old2>{_WON})(?:{_CNT})?(?:이|가)?\s*(?:아니라|아니고|말고)\s*(?P<new2>{_WON})(?:{_CNT})?\s*(?:이야|야|이에요|예요|입니다|(?:을|를)?\s*원(?:해|한대|하신대)[가-힣]{{0,3}}|(?:으로|로)\s*(?:해 ?(?:줘|주세요)|바꿔 ?(?:줘|주세요))?)?\W*$")
_AT = lazy(rf"^\W*(?:let['’]?s (?:do|make it|go with)|make it|we['’]?ll take|i['’]?ll take|change (?:it )?to|go with|do) (?P<k>\d[\d,]{{0,9}})(?:{_CNT})? (?:at|for) (?P<p>{_WON})(?: each| apiece| per unit)?\W*$"
          rf"|^\W*(?P<k2>\d[\d,]{{0,9}}){_CNT}(?:에|를|을)?\s*(?:개당|하나에|단가)\s*(?P<p2>{_WON})(?:에|으로|로)\s*(?:하자|해 ?(?:줘|주세요)|가자|할게|진행해 ?(?:줘|주세요)|진행하자)\W*$")
_SCRATCH = lazy(r"^\W*(?:(?:actually|no|sorry|wait|oh)[\s,]+)*(?:scratch (?:that|it|the last (?:one|change))|strike that|forget (?:that|the last) change|take that back|never ?mind that(?: change)?)\W*$|^\W*(?:아 ?)?(?:방금|아까|지금) ?(?:거|건|것은?|말한 ?(?:거|건)|한 ?(?:거|건))\s*(?:없던 ?(?:걸|일|것)로 ?(?:해 ?(?:줘|주세요)|하자)|무효(?:로 ?해 ?(?:줘|주세요))?|무시해 ?(?:줘|주세요))\W*$")
_FREE = lazy(r"^\W*(?:make (?:it |the )?)?(?:free (?:shipping|delivery)|(?:shipping|delivery) (?:is |should be |will be )?free|no (?:shipping|delivery)(?: (?:fee|cost|charge))?)(?: please)?\W*$|^\W*(?:무료 ?배송(?:으로|이야|입니다)?|배송(?:비|료)?(?:은|는|을|를)?\s*(?:무료|공짜|안 ?받)[가-힣]*)\s*(?:해 ?(?:줘|주세요)|바꿔 ?(?:줘|주세요)|하자|할게)?\W*$")
_ONE_BACK = lazy(r"^\W*(?P<a>[가-힣]{1,8}(?: [가-힣]{1,6})?)(?:은|는|만)\s*(?:다시\s*)?(?:되돌리|원래대로 ?(?:하|돌리)|돌려놓|취소하)고,?\s*(?P<b>[가-힣]{1,8}(?: [가-힣]{1,6})?)(?:은|는|만)?\s*(?:놔 ?둬|냅둬|그대로(?: ?(?:둬|놔 ?둬|유지해 ?줘))?|유지(?:해 ?줘)?|두(?:자|고)|남겨 ?(?:줘|둬))[가-힣 ]{0,6}\W*$"
                 r"|^\W*(?:put|set|change) (?:the )?(?P<a2>[a-z ]{3,20}?) back(?: (?:to (?:what|how) it was))?,? (?:and|but) (?:keep|leave) (?:the )?(?P<b2>[a-z ]{3,20}?)(?: (?:as (?:it is|is)|alone))?\W*$")
_INCL = r"(?:부가세|부가가치세|vat)\s*(?:를|을)?\s*(?:포함(?:해서|하여|한|된|으로|하면|인|이고)?|들어간|합쳐서?|더해서?)"
_GROSS = lazy(rf"^\W*(?:{_INCL}\s*(?:가격(?:으로|이)?\s*)?(?:단가|가격|개당)(?:은|는|이|가|를|을)?\s*(?P<p>{_WON})|(?:단가|가격|개당)(?:은|는|이|가|를|을)?\s*{_INCL}\s*(?P<p2>{_WON})|(?:단가|가격)(?:은|는|이|가|를|을)?\s*(?P<p3>{_WON})(?:인데|이고|에|은|는)?\s*{_INCL}(?:\s*(?:가격|금액|단가))?)\s*(?:이야|야|이에요|예요|입니다|으로|로)?\s*(?:해 ?(?:줘|주세요)|바꿔 ?(?:줘|주세요))?\W*$"
             rf"|^\W*(?:the |change the |set the |make the )?(?:unit )?price (?:is |to |of |= ?)?(?P<p4>{_WON})(?: each)?,? \(?(?:including|incl\.?|with|inclusive of) (?:vat|tax)(?: included)?\)?\W*$")
_EXACT = lazy(rf"^\W*(?:할인(?:을|율을?)?\s*(?:해서|넣어서|적용해서|조정해서?)\s*(?:총액(?:을|이)?\s*|합계(?:를|가)?\s*)?(?:딱\s*|정확히\s*)?(?P<n>{_WON})(?:에|으로|로|이|가)?\s*(?:딱\s*)?(?:맞춰|되게|나오게|만들어)\s*(?:해 ?)?(?:줘|주세요)?|(?:총액|합계)(?:를|을)?\s*(?:딱\s*)?(?P<n2>{_WON})(?:에|으로|로)?\s*(?:딱\s*)?맞게\s*할인(?:해 ?)(?:줘|주세요)|discount it (?:down )?to (?:exactly )?(?P<n3>{_WON})(?: in total| total)?)\W*$")

# --- lists
_EACH_ONE = lazy(r"^\W*(?:(?P<who>[가-힣 ,]{2,40}?)\s*)?(?:둘 ?다|셋 ?다|전부|모두|다|각각)?\s*(?P<k>하나|한 ?개|1 ?개|두 ?개|2 ?개|\d{1,3} ?개)씩\s*(?:더\s*)?(?:추가|늘려|더해|더|올려)\s*(?:해 ?)?(?:줘|주세요)?\W*$|^\W*(?:add )?(?P<k2>one|two|\d{1,3}) more of (?:each|both|all|every(?:thing| item))(?: please)?\W*$|^\W*add (?P<k3>one|two|\d{1,3}) (?:more )?(?:to|of) (?:each|both|all)(?: items?)?\W*$")
_RETURNED = lazy(rf"^\W*(?P<who>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)\s*(?P<of>\d{{1,7}}){_CNT}\s*(?:중에서?|가운데|중)\s*(?P<k>\d{{1,7}}){_CNT}(?:는|은|가|이|를|을)?\s*[가-힣 ]{{0,14}}?(?:반품|환불|취소|불량|파손|안 ?(?:사|살|받))[가-힣 ]{{0,14}}\W*$|^\W*(?P<k2>\d{{1,7}}) (?:of|out of) the (?P<of2>\d{{1,7}}) (?P<who2>[a-z ]{{2,20}}?) (?:is|are|was|were|got) (?:being )?(?:returned|defective|broken|faulty|sent back|cancell?ed)[a-z ,]{{0,30}}\W*$")
_OVER = lazy(rf"^\W*(?:(?:단가|가격|개당)(?:가|이)?\s*)?(?P<x>{_WON})(?:이|가|을|를|보다)?\s*(?P<op>넘는|초과(?:인|하는)?|이상(?:인)?|비싼|이하(?:인)?|미만(?:인)?|안 ?되는|싼)\s*(?:거|것|품목|제품|상품|항목)(?:들)?(?:만|은|는|에만|에)?\s*(?P<p>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}\s*(?:할인|깎|빼|세일)[가-힣 ]{{0,8}}\W*$"
              rf"|^\W*(?:give |take |apply )?(?P<p2>\d{{1,2}}(?:\.\d{{1,2}})?){_PC} (?:off|discount)(?: on| for| only)* (?:the )?(?:items?|products?|things|anything|everything|those) (?:that (?:cost|are) |costing |priced )?(?P<op2>over|above|more than|under|below|less than|at least) (?P<x2>{_WON})(?: each)?\W*$")
_SWAP_K = lazy(r"^\W*(?:swap|switch|exchange) (?:only )?the (?P<f>quantities|quantity|amounts|counts|prices|unit prices) (?:of|for|between) (?:the )?(?P<a>[a-z ]{2,20}?) (?:and|with) (?:the )?(?P<b>[a-z ]{2,20}?)\W*$|^\W*(?P<a2>[가-힣]{1,10}?)(?:이?랑|하고|과|와)\s*(?P<b2>[가-힣]{1,10}?)(?:의)?\s*(?P<f2>수량|개수|단가|가격)(?:만|을|를)?\s*(?:서로\s*)?(?:맞바꿔|바꿔|교환해)\s*(?:줘|주세요)?\W*$")
_FOR = lazy(rf"^\W*(?P<a>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)(?:(?:을|를)\s*|\s+(?:대신\s+)?)(?P<b>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)(?:으로|로)\s*(?:바꿔|교체해|변경해|대체해)\s*(?:줘|주세요|줄래)?[\s,.]*(?:(?:단가|가격|개당|하나에|한 ?개에)(?:은|는|이)?\s*(?P<p>{_WON})(?:이야|야|으로|로|에|이에요|예요|입니다)?)?\W*$"
             rf"|^\W*(?:please )?(?:replace|swap out|substitute) (?:the )?(?P<a2>[a-z ]{{2,20}}?) (?:with|for|by) (?P<b2>[a-z ]{{2,20}}?)(?: (?:at|for|costing) (?P<p2>{_WON})(?: each| apiece)?)?\W*$")

# --- questions
_LEFT = lazy(rf"^\W*(?:(?:총액|합계|견적)(?:에서|중에?|금액에서)?\s*)?(?:(?:선금|계약금|착수금)(?:으로|을)?\s*)?(?P<n>{_WON})(?:만|을|를)?\s*(?:먼저|우선|미리|선금으로|계약금으로|착수금으로)\s*(?:받|내|주|입금)[가-힣]{{0,4}}\s*[,]?\s*(?:잔금|나머지|남는 ?(?:돈|금액)|남은 ?(?:돈|금액))(?:은|는|이|가)?\s*(?:얼마|몇)[가-힣 ]{{0,12}}\W*$|^\W*(?:if )?(?:they|the client|the customer|we|i) (?:pays?|paid|gets?|receives?) (?P<n2>{_WON}) (?:first|up ?front|now|in advance),? (?:how much|what)(?: is|['’]s)? (?:the balance|left|the rest|remaining|still due|is left)[a-z ]{{0,20}}\W*$")
_PART = r"(?:\d ?차|선금|계약금|착수금|중도금|잔금|나머지|지금|나중에?|now|later|first|second|third|up ?front|the rest|on delivery|at the end|after(?:wards)?|deposit|balance|then)"
_PARTS_KO = lazy(rf"(?P<w>\d ?차|선금|계약금|착수금|중도금|잔금)(?:에|는|은|로|으로)?\s*(?P<p>\d{{1,3}}(?:\.\d{{1,2}})?){_PC}")
_PARTS_EN = lazy(rf"(?P<p>\d{{1,3}}(?:\.\d{{1,2}})?){_PC} (?P<w>now|later|first|second|up ?front|on delivery|at the end|afterwards|after|then|deposit|balance)\b")
_BILLED = lazy(r"나눠|나누|청구|분할|\b(?:bill|invoice|split|pay|charge)\b")
_GOAL = lazy(rf"(?:영업 ?이익률|이익률|마진율?|수익률|margin)(?:이|을|를|은|는)?\s*(?:of )?(?P<p>\d{{1,2}}(?:\.\d{{1,2}})?){_PC}|(?P<p2>\d{{1,2}}(?:\.\d{{1,2}})?){_PC} (?:profit |operating )?margin")
_COST = lazy(rf"(?:원가|매입가|사입가|제조 ?원가|unit cost|cost)(?:은|는|이|가| is| of|:)?\s*(?:개당\s*)?(?P<c>{_WON})")
_PRICE_Q = lazy(r"(?:단가|가격|판매가|얼마에)[가-힣 ]{0,10}(?:얼마|몇|팔아)|\b(?:what|which) (?:unit )?price\b|\bprice (?:do i|should|would)\b|\bhow much should i charge\b")
_VERSUS = lazy(rf"^\W*(?P<a>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)\s*(?:1 ?개|한 ?개|하나)?(?:의)?\s*(?:값|단가|가격)(?:이|은|는)?\s*(?P<b>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)\s*(?:값|단가|가격)?의?\s*몇\s?(?:%|퍼센트|프로|배)[가-힣]{{0,6}}\W*$|^\W*what (?:percent(?:age)?|share) of (?:the |a )?(?P<b2>[a-z ]{{2,20}}?)(?: price)? is (?:the |a )?(?P<a2>[a-z ]{{2,20}}?)(?: price)?\W*$")


class Item(NamedTuple):
    num: int
    name: str
    qty: Any
    price: Any


def _amount(text: str) -> Any:
    x = plainsums.amount(text).value
    return int(x) if float(x).is_integer() else x


def _plain(x: Any) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:.4f}".rstrip("0")


def _quote(a: "Agent") -> Optional[Tuple[Any, Any, Any]]:
    """(job, quantity claim, price claim) of the newest quote with one quantity and one unit price."""
    for job in a._jobs():
        if isinstance(job.skill, lists.ListSkill) or not isinstance(job.skill, SpecSkill):
            continue
        by = {i["id"].rpartition(".")[2].partition("@")[0]: job.state.get(i["id"]) for i in job.skill.inputs}
        qty, price = by.get("qty") or by.get("quantity"), by.get("price")
        if qty is not None and price is not None:
            return job, qty, price
    return None


def _items(a: "Agent") -> Tuple[Any, List[Item]]:
    for job in a._jobs():
        if isinstance(job.skill, lists.ListSkill) and job.skill.items:
            p, s = job.skill.name if job.skill.name.startswith("list") else "", job.state
            p = next((i["id"].split(".")[0] for i in job.skill.inputs), p)
            at = f"@{job.skill.name.split('@')[1]}" if "@" in job.skill.name else ""
            get = lambda f, i: getattr(s.get(f"{p}.{f}{i}{at}"), "value", None)  # noqa: E731,B023
            rows = [Item(i, name, get("q", i), get("u", i)) for i, name in job.skill.items]
            if all(type(r.qty) in (int, float) and type(r.price) in (int, float) for r in rows):
                return job, rows
    return None, []


def _named(rows: List[Item], said: str) -> Optional[Item]:
    w = re.sub(r"^the ", "", " ".join(said.lower().split()))
    return next((r for r in rows if r.name.lower() == w or r.name.isascii() and r.name.lower().rstrip("s") == w.rstrip("s")), None)


def _by(a: "Agent", old: Any) -> str:
    """The name of the one input whose value is `old`, or ""."""
    hits = [job.skill.label(c.id) for job in a._jobs() if isinstance(job.skill, SpecSkill) for i in job.skill.inputs for c in [job.state.get(i["id"])] if c is not None and type(c.value) in (int, float) and abs(c.value - old) < 1e-9]
    return hits[0] if len(hits) == 1 else ""


# --- one sentence into plain ones ----------------------------------------------------------------------------------------------------
def _tiers(a: "Agent", t: str, say: Any) -> List[str]:
    if _quote(a) is None and not _items(a)[1]:
        return []
    if _TIERS.match(t) and _BY_AMOUNT.search(t) or _TIERS.match(t) and len(_TIER_ONE.findall(t)) > 1:
        rows = [(m.group("n"), "초과" if m.group("op") in ("넘으면", "초과") else "이상", m.group("p")) for m in _TIER_ONE.finditer(t)]
        return [", ".join(f"{'수량이 ' if i == 0 else ''}{n}개 {op}이면 할인 {p}%" for i, (n, op, p) in enumerate(rows))]
    if t.isascii() and _TIERS_EN.match(t) and (len(_TIER_ONE_EN.findall(t)) > 1 or re.search(r"volume|quantity|bulk|tier|or more|\+|units?|and up", t)):
        rows = [(m.group("n"), m.group("p")) for m in _TIER_ONE_EN.finditer(t)]
        return [", ".join(f"if the quantity is {n} or more, discount {p}%" for n, p in rows)]
    return []


def _values(a: "Agent", t: str, say: Any) -> List[str]:
    m = _KEPT.match(t)
    if m:   # "수량은 27로 하고 단가는 그대로": what stays needs no word
        t = f"{m.group('do')} 해줘" if m.group("do") else m.group("do2")
        return _values(a, t, say) or [t]
    m = _RATHER.search(t)
    if m and not re.search(r"[?？]", t):
        return [t[:m.start("a")] + t[m.start("b"):]]
    m = _NOT_OLD.match(t)
    if m:
        new, old = _amount(m.group("new") or m.group("new2")), _amount(m.group("old") or m.group("old2"))
        name = _by(a, old)
        return [say(f"{i18n.josa(name, '을/를')} {_plain(new)}로 바꿔줘", f"change the {name} to {_plain(new)}")] if name else []
    m = _SCRATCH.match(t)
    if m:
        return [say("되돌려줘", "undo")]
    quote = _quote(a)
    if quote is None:
        return []
    job, qty, price = quote
    label = lambda c: job.skill.label(c.id)  # noqa: E731
    m = _AT.match(t)
    if m:
        k, p = _amount(m.group("k") or m.group("k2")), _amount(m.group("p") or m.group("p2"))
        return [say(f"{label(qty)} {_plain(k)}개, {label(price)} {_plain(p)}원으로 바꿔줘", f"change the {label(qty)} to {_plain(k)} and the {label(price)} to {_plain(p)}")]
    m = _GROSS.match(t)
    if m:
        p = _plain(_amount(next(x for x in m.groups() if x)))
        return [f"단가 {p}원(부가세 포함)으로 바꿔줘"] if say.ko else [f"change the unit price to {p}", "make the price (VAT included)"]
    m = _EXACT.match(t)
    if m:
        goal = _amount(next(x for x in m.groups() if x))
        prefix, at = qty.id.split(".")[0], qty.id.partition("@")[2]
        full = _tried_at(job, f"{prefix}.discount" + (f"@{at}" if at else ""), 0, f"{prefix}.total" + (f"@{at}" if at else ""))
        if full and 0 < goal < full:
            return [say(f"할인율을 {_plain(round((1 - goal / full) * 100, 4))}%로 바꿔줘", f"change the discount to {_plain(round((1 - goal / full) * 100, 4))}%")]
    return []


def _tried_at(job: Any, cid: str, value: Any, total: str) -> Optional[float]:
    state = job.state.copy()
    c = state.get(cid)
    if c is None:
        return None
    put = c.clone()
    put.value = value
    state.correct_all([put])
    got = inquiry._finish(job.skill, state).get(total)
    return float(got.value) if got is not None and type(got.value) in (int, float) else None


def _of_change(a: "Agent", t: str, say: Any) -> List[str]:
    if _FREE.match(t) and any("shipping" in i["id"] for job in a._jobs() if isinstance(job.skill, SpecSkill) for i in job.skill.inputs):
        return [say("배송비를 0원으로 바꿔줘", "change the shipping to 0")]
    m = _ONE_BACK.match(t)
    if m:
        one, other = m.group("a") or m.group("a2"), m.group("b") or m.group("b2")
        return [say(f"{one} 변경은 취소하고 {other}만 유지해줘", f"undo the {one} change and keep the {other}")]
    return []


def _of_list(a: "Agent", t: str, say: Any) -> List[str]:
    job, rows = _items(a)
    if not rows:
        return []
    m = _EACH_ONE.match(t)
    if m:
        word = m.group("k") or m.group("k2") or m.group("k3")
        k = {"하나": 1, "한개": 1, "두개": 2, "one": 1, "two": 2}.get(word.replace(" ", "")) or int(re.sub(r"\D", "", word))
        who = [w for w in re.split(r"\s*(?:,|이?랑|하고|과|와)\s*|\s+", m.group("who") or "") if w and w not in ("둘", "다", "전부", "모두", "각각", "것", "거", "더")]
        some = [r for r in (_named(rows, w) for w in who) if r is not None]
        if len(some) != len(who):
            return []
        return [_quantities([(r, r.qty + k) for r in some or rows], say)]
    m = _RETURNED.match(t)
    if m:
        g = {k: m.group(k) or m.group(k + "2") for k in ("who", "of", "k")}
        r = _named(rows, g["who"])
        return [_quantities([(r, r.qty - int(g["k"]))], say)] if r is not None and r.qty == int(g["of"]) and int(g["k"]) < r.qty else []
    m = _OVER.match(t)
    if m:
        x, op, p = _amount(m.group("x") or m.group("x2")), m.group("op") or m.group("op2"), m.group("p") or m.group("p2")
        high, same = bool(re.match(r"넘|초과|이상|비싼|over|above|more|at least", op)), bool(re.match(r"이상|이하|at least", op))
        some = [r for r in rows if (r.price > x if high else r.price < x) or same and r.price == x]
        if not some:
            a._notices.append(say("그 조건에 맞는 항목이 없습니다.", "No item meets that."))
            return []
        if len(some) == len(rows):
            return [say(f"할인율을 {p}%로 바꿔줘", f"change the discount to {p}%")]
        return [say(f"{r.name}만 {p}% 할인해줘", f"{p}% off the {r.name} only") for r in some]
    m = _SWAP_K.match(t)
    if m:
        one, two = _named(rows, m.group("a") or m.group("a2")), _named(rows, m.group("b") or m.group("b2"))
        if one is None or two is None:
            return []
        if re.search(r"price|단가|가격", m.group("f") or m.group("f2")):
            return [say(f"{one.name} 단가 {_plain(two.price)}원, {two.name} 단가 {_plain(one.price)}원으로 바꿔줘", f"change {one.name} unit price to {_plain(two.price)} and {two.name} unit price to {_plain(one.price)}")]
        return [_quantities([(one, two.qty), (two, one.qty)], say)]
    m = _FOR.match(t)
    if m:
        one, new = _named(rows, m.group("a") or m.group("a2")), (m.group("b") or m.group("b2")).strip()
        if one is None or _named(rows, new) is not None or re.search(r"\d|할인|무료|이름|수량|단가|가격", new):
            return []
        p = m.group("p") or m.group("p2")
        out = [say(f"{one.name} 이름을 {i18n.josa(new, '으로/로')} 바꿔줘", f"rename {one.name} to {new}")]
        return out + ([say(f"{new} 단가를 {_plain(_amount(p))}원으로 바꿔줘", f"change {new} unit price to {_plain(_amount(p))}")] if p else [])
    return []


def _quantities(rows: List[Tuple[Item, Any]], say: Any) -> str:
    if say.ko:
        return ", ".join(f"{r.name} {_plain(q)}개" for r, q in rows) + "로 바꿔줘"
    return "change " + " and ".join(f"{r.name} quantity to {_plain(q)}" for r, q in rows)


def full(a: "Agent", text: str) -> List[str]:
    """The plain messages `text` stands for, in order; [] when it is to be read as it is."""
    t = " ".join(text.lower().split())
    if not t or len(t) > MAX_CHARS or not a._jobs():
        return []
    say = inquiry._Words(a.lang)
    for read in (_tiers, _values, _of_change, _of_list):
        got = read(a, t, say)
        if got and got != [t]:
            _log.info("read as: %s", got)
            return got
    return []


# --- questions the plain readers do not know ------------------------------------------------------------------------------------------
def _total(a: "Agent") -> Optional[Tuple[Any, Any]]:
    from . import onward
    got = onward._end([j for j in a._jobs() if isinstance(j.skill, SpecSkill)])
    return (got[1], got[2]) if got else None


def _asked(a: "Agent", t: str) -> Optional[Tuple[str, str]]:
    from .onward import _money
    m = _LEFT.match(t)
    if m:
        got, paid = _total(a), _amount(m.group("n") or m.group("n2"))
        if got is None:
            return None
        state, c = got
        if paid > c.value:
            return (f"먼저 받는 {_money(state, paid)}이 {c.label} {_money(state, c.value)}보다 많아 잔금이 없습니다.", f"{_money(state, paid)} is more than the {c.label} of {_money(state, c.value)}, so nothing is left.")
        return (f"잔금은 {_money(state, c.value - paid)}입니다({c.label} {_money(state, c.value)} 가운데 {_money(state, paid)}을 먼저 받습니다).", f"{_money(state, c.value - paid)} is left of the {c.label}, {_money(state, c.value)}, after {_money(state, paid)}.")
    parts = [(m.group("w"), float(m.group("p"))) for m in (_PARTS_EN if t.isascii() else _PARTS_KO).finditer(t)]
    if len(parts) > 1 and abs(sum(p for _, p in parts) - 100) < 1e-6 and _BILLED.search(t) and len(re.findall(r"\d+(?:\.\d+)?\s?(?:%|퍼센트|프로|percent)", t)) == len(parts):
        got = _total(a)
        if got is None:
            return None
        state, c = got
        ko = ", ".join(f"{w} {_money(state, c.value * p / 100)}({i18n.number(p)}%)" for w, p in parts)
        en = ", ".join(f"{_money(state, c.value * p / 100)} {w} ({i18n.number(p)}%)" for w, p in parts)
        return (f"{c.label} {_money(state, c.value)}을 나누면 {ko}입니다.", f"The {c.label} of {_money(state, c.value)}: {en}.")
    goal, cost = _GOAL.search(t), _COST.search(t)
    if goal and cost and _PRICE_Q.search(t):
        p, x = float(goal.group("p") or goal.group("p2")), _amount(cost.group("c"))
        need = x / (1 - p / 100)
        return (f"원가가 {i18n.number(x)}이고 이익률을 {i18n.number(p)}%로 하려면 단가는 {i18n.number(round(need))}입니다(부가세 전, 원가 ÷ {i18n.number(100 - p)}%). 값은 바꾸지 않았습니다.",
                f"With a cost of {i18n.number(x)}, a margin of {i18n.number(p)}% takes a unit price of {i18n.number(round(need))} before VAT. Nothing was changed.")
    m = _VERSUS.match(t)
    if m:
        rows = _items(a)[1]
        one, two = _named(rows, m.group("a") or m.group("a2")), _named(rows, m.group("b") or m.group("b2"))
        if one is None or two is None or one is two or not two.price:
            return None
        pc = i18n.number(round(one.price / two.price * 100, 1))
        return (f"{one.name} 단가 {i18n.number(one.price)}은 {two.name} 단가 {i18n.number(two.price)}의 {pc}%입니다.", f"The {one.name} at {i18n.number(one.price)} are {pc}% of the {two.name} at {i18n.number(two.price)}.")
    return None


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or not a._jobs():
        return None
    got = _asked(a, t)
    if got is not None:
        a.n += 1
        return notes.tell(a, text, a.n, "worked", got[0] if i18n.template_lang(a.lang) == "ko" else got[1])
    plain = full(a, text)
    if not plain:
        return None
    out: List["Answer"] = []
    for i, line in enumerate(plain):
        out += a._read(Message(line, whole(text) if i == 0 else line, getattr(text, "redacted", False)))
    return out


def reads(a: "Agent", text: str) -> bool:
    """Whether `text` is one of these, which a connected model would not know how to put on the values there are."""
    said = len(a._notices)
    try:
        t = " ".join(text.lower().split())
        return len(t) <= MAX_CHARS and bool(a._jobs()) and (_asked(a, t) is not None or bool(full(a, text)))
    finally:
        del a._notices[said:]


__all__ = ["answer", "full", "reads"]
