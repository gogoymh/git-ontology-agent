"""The kinds of list that hold something else than a cost: scores, stock, votes, a household ledger, credits, weighted
values, a cash flow and a scorecard.

    점수: 철수 80, 영희 90, 민수 70                 재고 표: 사과 10개, 배 5개
    가계부: 수입 300만원, 월세 50만원               학점 계산: 국어 3학점 4.5, 수학 3학점 4.0
    현금흐름: 1월 +100, 2월 -50                     평가표: A업체 가격 7점 품질 9점, 가중치 가격 60% 품질 40%

A kind is one row of `KINDS`: how its head is called, which values an item has, and the claims computed from them. Reading,
correcting, adding, taking out and undoing are the ones of every list (goa.lists)."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import arith, i18n
from .ontology import DECISION, FINDING
from .patterns import lazy
from .specskill import EXTRA

SCORE, STOCK, VOTE, LEDGER, GPA, WEIGHTED, FLOW, CARD = "score", "stock", "vote", "ledger", "gpa", "weighted", "flow", "card"
_INCOME = lazy(r"수입|월급|급여|봉급|보너스|상여|용돈|이자 ?소득|매출|환급|연금|\b(?:income|salary|wages?|pay|paycheck|bonus|revenue|pension|refund)\b", re.IGNORECASE)


def _t(en: str, ko: str) -> Dict[str, str]:
    return {"en": en, "ko": ko}


def income(name: str) -> bool:
    return bool(_INCOME.search(name))


# --- what the results are computed with ---------------------------------------------------------------------------------------
def _ranked(val: Any, lang: str) -> str:
    """[[name, value], ...] -> "영희 90, 철수 80", the highest first; equal ones stay in the order of the list."""
    return ", ".join(f"{name} {i18n.number(v)}" for name, v in sorted(val, key=lambda r: -r[1]))


def _off_weights(val: Any, lang: str) -> str:
    """A warning when percentages that should make 100 do not."""
    whole = round(sum(val), 6)
    if whole == 100:
        return ""
    shown = i18n.number(whole)
    return f" (가중치 합이 {shown}%라서 100%로 환산했습니다)" if lang == "ko" else f" (the weights make {shown}%, so I scaled them to 100%)"


EXTRA.update({"ranked": _ranked, "off_weights": _off_weights})


# --- the claims of each kind ----------------------------------------------------------------------------------------------------
class Build(NamedTuple):
    """What a kind is built with: `make(id, label, depends_on, value, type)` adds a claim and gives its id."""
    items: List[Tuple[int, str]]
    values: Dict[str, List[str]]     # field -> the ids of it, in the order of the items
    make: Callable[..., str]
    criteria: List[Tuple[int, str]]  # of a scorecard


def _ref(cid: str) -> Dict[str, str]:
    return {"ref": cid}


def _sum(ids: List[str]) -> Dict[str, Any]:
    return {"sum": [_ref(x) for x in ids]}


def _pairs(b: Build, ids: List[str]) -> List[Any]:
    return [[name, _ref(x)] for (_, name), x in zip(b.items, ids)]


def _scores(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("total score", "총점"), a, _sum(a))
    mean = b.make("mean", _t("average", "평균"), [total], {"round": [{"div": [_ref(total), len(a)]}, 2]})
    b.make("summary", _t("ranking", "순위표"), [mean, *a], {"format": _t("average {mean}; {ranked}", "평균 {mean}, 높은 순서로 {ranked}"), "args": {
        "mean": _ref(mean), "ranked": {"ranked": _pairs(b, a)}}}, DECISION)


def _stock(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("stock in all", "재고 합계"), a, _sum(a))
    b.make("summary", _t("stock left", "남은 재고"), [total, *a], {"format": ", ".join(f"{_plain(name)} {{a{i}}}" for i, name in b.items), "args": {
        f"a{i}": _ref(x) for (i, _), x in zip(b.items, a)}}, DECISION)


def _votes(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("votes cast", "전체 표"), a, _sum(a))
    b.make("summary", _t("result", "개표 결과"), [total, *a], {"format": _t("{ranked} ({total} votes)", "{ranked}(모두 {total}표)"), "args": {
        "ranked": {"ranked": _pairs(b, a)}, "total": _ref(total)}}, DECISION)


def _ledger(b: Build) -> None:
    a = b.values["a"]
    came = [x for (_, name), x in zip(b.items, a) if income(name)]
    went = [x for x in a if x not in came]
    got = b.make("in", _t("money in", "총수입"), came, _sum(came) if came else 0)
    out = b.make("out", _t("money out", "총지출"), went, _sum(went) if went else 0)
    left = b.make("left", _t("money left", "남는 돈"), [got, out], {"sub": [_ref(got), _ref(out)]}, DECISION)
    b.make("rate", _t("savings rate", "저축률"), [left, got], {"if": [{"lte": [_ref(got), 0]}, 0, {"round": [{"div": [{"mul": [_ref(left), 100]}, _ref(got)]}, 2]}]})
    b.make("summary", _t("in and out", "수입과 지출"), [got, out], {"format": _t("{in} in − {out} out", "수입 {in} − 지출 {out}"), "args": {"in": _ref(got), "out": _ref(out)}}, DECISION)


def _weighed(b: Build, value: Dict[str, str], note: bool) -> None:
    g, w = b.values["g"], b.values["w"]
    whole = b.make("weights", _t("weights in all" if note else "credits in all", "가중치 합" if note else "총학점"), w, _sum(w))
    top = {"sum": [{"mul": [_ref(x), _ref(y)]} for x, y in zip(g, w)]}
    mean = b.make("mean", value, [whole, *g, *w], {"round": [{"div": [top, _ref(whole)]}, 2]}, DECISION)
    text = _t("{mean} over {whole}%{note}" if note else "{mean} over {whole} credits", "{mean}(가중치 합 {whole}%){note}" if note else "{mean}({whole}학점)")
    b.make("summary", _t("summary", "요약"), [mean, whole, *w], {"format": text, "args": {"mean": _ref(mean), "whole": _ref(whole), "note": {"off_weights": [_ref(x) for x in w]}}}, DECISION)


def _flow(b: Build) -> None:
    before, held = "", []
    for (i, name), x in zip(b.items, b.values["a"]):
        before = b.make(f"r{i}", {k: f"{name} {v}" for k, v in _t("balance", "잔액").items()}, [before, x] if before else [x], _sum([before, x]) if before else _ref(x))
        held.append(before)
    b.make("total", _t("final balance", "마지막 잔액"), [before], _ref(before))
    b.make("summary", _t("running balance", "누적 잔액"), held, {"format": ", ".join(f"{_plain(name)} {{r{i}}}" for i, name in b.items), "args": {
        f"r{i}": _ref(x) for (i, _), x in zip(b.items, held)}}, DECISION)


def _card(b: Build) -> None:
    w = b.values["w"]
    whole = b.make("weights", _t("weights in all", "가중치 합"), w, _sum(w))
    done = []
    for k, (i, name) in enumerate(b.items):
        v = b.values["v"][k * len(w):(k + 1) * len(w)]
        done.append(b.make(f"s{i}", {k_: f"{name} {t}" for k_, t in _t("score", "종합 점수").items()}, [whole, *v, *w],
                           {"round": [{"div": [{"sum": [{"mul": [_ref(x), _ref(y)]} for x, y in zip(v, w)]}, _ref(whole)]}, 2]}))
    b.make("summary", _t("ranking", "순위표"), [*done, *w], {"format": "{ranked}{note}", "args": {
        "ranked": {"ranked": _pairs(b, done)}, "note": {"off_weights": [_ref(x) for x in w]}}}, DECISION)


def _plain(name: str) -> str:
    return name.replace("{", "").replace("}", "")


class Kind(NamedTuple):
    title: Dict[str, str]
    triggers: List[str]
    head: Any                                   # what the words before the colon say
    fields: str                                 # the values of an item: "a", or "g" and "w"
    words: Dict[str, Dict[str, str]]            # field -> its name
    unit: Dict[str, str]                        # what an amount of it is counted in, after the number
    low: Optional[float]                        # the least an amount can be
    build: Callable[[Build], None]
    moves: bool = False                         # "사과 3개 팔렸어" and "피자 3표 추가" change an amount by that many
    ranked: bool = False                        # more is better: it has a first place


_NONE = _t("", "")
KINDS: Dict[str, Kind] = {
    GPA: Kind(_t("grade average", "학점"), ["학점 계산", "평점", "gpa"], lazy(r"학점|\bgpa\b"), "gw", {"g": _t("grade", "평점"), "w": _t("credits", "학점")}, _NONE, 0,
              lambda b: _weighed(b, _t("grade average", "평균 평점"), False)),
    WEIGHTED: Kind(_t("weighted average", "가중평균"), ["가중평균", "가중 평균", "weighted average"], lazy(r"가중 ?평균|\bweighted (?:average|mean)\b"), "gw",
                   {"g": _t("value", "점수"), "w": _t("weight", "가중치")}, _NONE, None, lambda b: _weighed(b, _t("weighted average", "가중평균"), True)),
    CARD: Kind(_t("scorecard", "평가표"), ["평가표", "채점표", "scorecard"], lazy(r"평가표|채점표|비교 ?평가|\bscore ?card\b"), "vw", {"v": _t("score", "점수"), "w": _t("weight", "가중치")},
               _t(" points", "점"), 0, _card, ranked=True),
    SCORE: Kind(_t("scores", "점수"), ["점수", "성적", "scores"], lazy(r"점수|성적|\bscores?\b"), "a", {"a": _t("score", "점수")}, _t("", "점"), 0, _scores, ranked=True),
    VOTE: Kind(_t("vote", "투표"), ["투표", "득표", "votes"], lazy(r"투표|득표|\bvotes?\b|\bpoll\b"), "a", {"a": _t("votes", "표")}, _t(" votes", "표"), 0, _votes, moves=True, ranked=True),
    STOCK: Kind(_t("stock", "재고"), ["재고", "stock"], lazy(r"^\W*(?:\w+ )?(?:재고|\bstock|\binventory)(?: ?(?:표|목록|현황|list|table|count))?\W*$"), "a", {"a": _t("stock", "재고")}, _NONE, 0, _stock, moves=True),
    LEDGER: Kind(_t("household ledger", "가계부"), ["가계부", "지출", "수입", "budget"], lazy(r"가계부|살림|생활비|예산|수입.{0,5}지출|\bbudget\b|\bhousehold\b|\bincome and\b"), "a", {"a": _t("amount", "금액")}, _NONE, 0, _ledger),
    FLOW: Kind(_t("cash flow", "현금흐름"), ["현금흐름", "현금 흐름", "cash flow"], lazy(r"현금 ?흐름|\bcash ?flow\b"), "a", {"a": _t("amount", "금액")}, _NONE, None, _flow),
}

# --- reading an item --------------------------------------------------------------------------------------------------------------
_N = rf"[₩$]?(?:{arith.AMOUNT})"
_NAME = r"(?P<name>(?:\d{1,4}\s?)?[^\d:：₩$+−,-]{1,30}?)"
_ENTRY = lazy(rf"^{_NAME}\s*[:：=]?\s*(?P<sign>[-+−])?\s*(?P<n>{_N})\s?(?P<unit>[가-힣]{{1,3}}|[a-z]{{1,9}})?$", re.IGNORECASE)
_CREDIT = lazy(rf"^(?P<name>[^\d:：]{{1,30}}?)\s*[:：]?\s*(?P<w>\d{{1,2}}(?:\.\d)?)\s?(?:학점|credits?|cr\b)[\s,)]*(?P<g>\d(?:\.\d{{1,2}})?|[a-f][+0-]?(?![a-z]))\s?(?:점)?$", re.IGNORECASE)
_CREDIT_AFTER = lazy(rf"^(?P<name>[^\d:：]{{1,30}}?)\s*[:：]?\s*(?P<g>\d(?:\.\d{{1,2}})?|[a-f][+0-]?(?![a-z]))\s?(?:점)?\s*[(/]?\s*(?P<w>\d{{1,2}}(?:\.\d)?)\s?(?:학점|credits?|cr)\)?$", re.IGNORECASE)
_WEIGHT = lazy(r"^(?P<name>[^\d:：]{0,30}?)\s*[:：]?\s*(?P<g>-?\d[\d,]*(?:\.\d+)?)\s?(?:점|points?|pts?)?\s*(?:의|에|at|with|[x×*@(])?\s*(?:가중치|비중|weight)?\s*(?P<w>\d{1,3}(?:\.\d+)?)\s?(?:%|퍼센트|percent)\)?$", re.IGNORECASE)
_LETTER = {"a+": 4.5, "a": 4.0, "a0": 4.0, "b+": 3.5, "b": 3.0, "b0": 3.0, "c+": 2.5, "c": 2.0, "c0": 2.0, "d+": 1.5, "d": 1.0, "d0": 1.0, "f": 0}
_MARK = lazy(r"(?P<of>[^\W\d_]+)\s*[:：]?\s*(?P<n>\d+(?:\.\d+)?)\s?(?P<unit>%|퍼센트|percent|점|points?|pts?)?", re.IGNORECASE)
_WEIGHTS = lazy(r"^\W*(?:가중치|비중|배점|weights?)(?:은|는)?\s*[:：]?\s*", re.IGNORECASE)


def number(text: str) -> Any:
    x = arith.amount(re.sub(r"^[₩$]", "", text.strip()))
    return int(x) if float(x).is_integer() else x


def entry(part: str, kind: str, count: int) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(name, field -> value) of one item; `count` is how many come before it, for one without a name."""
    part = part.strip(" \t.。!~•·").strip()
    if kind == GPA:
        m = _CREDIT.match(part) or _CREDIT_AFTER.match(part)
        if not m or not re.search(r"[^\W\d_]", m.group("name")):
            return None
        g = m.group("g").lower()
        return " ".join(m.group("name").split()), {"g": _LETTER[g] if g in _LETTER else number(g) if g[0].isdigit() else None, "w": number(m.group("w"))}
    if kind == WEIGHTED:
        m = _WEIGHT.match(part)
        if not m:
            return None
        name = " ".join(m.group("name").split()) or (f"{count + 1}번" if re.search(r"[가-힣]", part) else f"no. {count + 1}")
        return name, {"g": number(m.group("g")), "w": number(m.group("w"))}
    m = _ENTRY.match(part)
    if not m or not re.search(r"[^\W\d_]", m.group("name")):
        return None
    if m.group("sign") in ("-", "−") and KINDS[kind].low is not None:
        return None
    x = number(m.group("n"))
    return " ".join(m.group("name").split()), {"a": -x if m.group("sign") in ("-", "−") else x}


class Card(NamedTuple):
    vendors: List[str]
    criteria: List[str]
    values: List[List[Any]]    # by vendor, then by criterion
    weights: List[Any]


def marks(part: str) -> List[Tuple[str, Any]]:
    return [(m.group("of"), number(m.group("n"))) for m in _MARK.finditer(part)]


def card(parts: List[str]) -> Optional[Card]:
    """The vendors, criteria, scores and weights of a scorecard; without weights every criterion counts the same."""
    rows: Dict[str, Dict[str, Any]] = {}
    weights: Dict[str, Any] = {}
    for part in parts:
        m = _WEIGHTS.match(part)
        got = marks(part[m.end():] if m else part)
        if not got:
            return None
        if m:
            weights.update(got)
            continue
        first = _MARK.search(part)
        name = " ".join(part[:first.start()].strip(" :：-").split())
        if not name or name in rows:  # "품질 40%" after "가중치 가격 60%,"
            if weights and not name:
                weights.update(got)
                continue
            return None
        rows[name] = dict(got)
    names = list(dict.fromkeys(k for r in rows.values() for k in r))
    if len(rows) < 2 or not names or any(set(r) != set(names) for r in rows.values()) or weights and set(weights) != set(names):
        return None
    return Card(list(rows), names, [[r[k] for k in names] for r in rows.values()], [weights.get(k, round(100 / len(names), 4)) for k in names])


__all__ = ["CARD", "KINDS", "Build", "Card", "Kind", "card", "entry", "income", "marks"]
