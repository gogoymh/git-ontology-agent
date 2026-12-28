"""The kinds of list that hold something else than a cost: scores, stock, votes, a household ledger, credits, weighted
values, a cash flow, a scorecard, a recipe, a portfolio, subscriptions, risks, an agenda, a roster, goals, a cost sheet and
prices by size.

    점수: 철수 80, 영희 90, 민수 70                 재고 표: 사과 10개, 배 5개
    가계부: 수입 300만원, 월세 50만원               학점 계산: 국어 3학점 4.5, 수학 3학점 4.0
    현금흐름: 1월 +100, 2월 -50                     평가표: A업체 가격 7점 품질 9점, 가중치 가격 60% 품질 40%
    레시피 4인분: 밀가루 200g, 계란 2개            위험 목록: 일정 지연 확률 30% 피해 1000만원, ...
    장보기 목록: 우유 2개, 계란 30개               월 매출: 1월 100만원, 2월 120만원
    식단: 아침 400kcal, 점심 700kcal               운동 기록: 월 5km, 수 7km
    목표: 매출 목표 10억 현재 6억                    단위 가격 비교: A 500g 6000원, B 800g 8800원

A kind is one row of `KINDS`: how its head is called, which values an item has, and the claims computed from them. Reading,
correcting, adding, taking out and undoing are the ones of every list (goa.lists)."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import arith, i18n, numerals, quantity
from .ontology import DECISION, FINDING
from .patterns import later, lazy
from .specskill import EXTRA

compare = later("compare")
SCORE, STOCK, VOTE, LEDGER, GPA, WEIGHTED, FLOW, CARD = "score", "stock", "vote", "ledger", "gpa", "weighted", "flow", "card"
SHOPPING, SERIES, MEALS, WORKOUT, COMPARE = "shopping", "series", "meals", "workout", "compare"
PAY = "pay"
RECIPE, PORTFOLIO, SUBS, RISK, AGENDA, ROSTER, GOAL, COST, SIZES = "recipe", "portfolio", "subscriptions", "risk", "agenda", "roster", "goal", "cost", "sizes"
_INCOME = lazy(r"수입|월급|급여|연봉|봉급|보너스|상여|용돈|이자 ?소득|매출|환급|연금|\b(?:income|salary|wages?|pay|paycheck|bonus|revenue|pension|refund)\b", re.IGNORECASE)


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


def _listed(val: Any, lang: str) -> str:
    """[[name, value, unit], ...] -> "밀가루 300g, 계란 3개", in the order of the list."""
    return ", ".join(f"{name} {v if isinstance(v, str) else i18n.number(v)}{unit}" for name, v, unit in val)


def _cheapest(val: Any, lang: str) -> str:
    """[[name, price of one], ...] -> which costs the least for its size."""
    low = min(v for _, v in val)
    names = ", ".join(name for name, v in val if v == low)
    return f"{i18n.josa(names, '이/가')} 가장 쌉니다" if lang == "ko" else f"{names} costs the least"


EXTRA.update({"ranked": _ranked, "off_weights": _off_weights, "listed": _listed, "cheapest": _cheapest})


# --- the claims of each kind ----------------------------------------------------------------------------------------------------
class Build(NamedTuple):
    """What a kind is built with: `make(id, label, depends_on, value, type)` adds a claim and gives its id."""
    items: List[Tuple[int, str]]
    values: Dict[str, List[str]]     # field -> the ids of it, in the order of the items
    make: Callable[..., str]
    criteria: List[Tuple[int, str]]  # of a scorecard
    units: List[str]                 # what each item is counted in: "g", "개"
    base: Any = 1                    # how many servings the amounts of a recipe are for
    got: Any = {}                    # item number -> the claim that says it was bought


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


def _rows(b: Build, ids: List[str], units: Optional[List[str]] = None) -> Dict[str, Any]:
    return {"listed": [[name, _ref(x), u] for (_, name), x, u in zip(b.items, ids, units or [""] * len(ids))]}


def _in(label: Dict[str, str], name: str, unit: str = "") -> Dict[str, str]:
    return {k: f"{name} {v}" + (f"({unit})" if unit else "") for k, v in label.items()}


def _recipe(b: Build) -> None:
    serves = b.values["serves"][0]
    done = [b.make(f"s{i}", _in(_t("needed", "필요량"), name, u), [x, serves], {"round": [{"div": [{"mul": [_ref(x), _ref(serves)]}, b.base]}, 2]})
            for (i, name), x, u in zip(b.items, b.values["a"], b.units)]
    b.make("summary", _t("ingredients", "재료"), [serves, *done], {"format": _t("for {n}: {rows}", "{n}인분에 {rows}"), "args": {"n": _ref(serves), "rows": _rows(b, done, b.units)}}, DECISION)


def _portfolio(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("total value", "평가액 합계"), a, _sum(a))
    part = [b.make(f"r{i}", _in(_t("weight", "비중"), name), [x, total], {"if": [{"lte": [_ref(total), 0]}, 0, {"round": [{"div": [{"mul": [_ref(x), 100]}, _ref(total)]}, 1]}]})
            for (i, name), x in zip(b.items, a)]
    b.make("summary", _t("weights", "자산 비중"), [total, *part], {"format": _t("{total} in all; {rows}", "합계 {total}, {rows}"), "args": {"total": _ref(total), "rows": _rows(b, part, ["%"] * len(part))}}, DECISION)


def _subs(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("monthly total", "월 합계"), a, _sum(a))
    year = b.make("year", _t("yearly total", "연간 합계"), [total], {"mul": [_ref(total), 12]})
    b.make("summary", _t("subscription cost", "구독료"), [total, year], {"format": _t("{total} a month, {year} a year", "한 달 {total}, 1년 {year}"), "args": {"total": _ref(total), "year": _ref(year)}}, DECISION)


def _risks(b: Build) -> None:
    done = [b.make(f"s{i}", _in(_t("expected loss", "예상 손실"), name), [g, w], {"round": [{"div": [{"mul": [_ref(g), _ref(w)]}, 100]}, 2]})
            for (i, name), g, w in zip(b.items, b.values["g"], b.values["w"])]
    total = b.make("total", _t("expected loss in all", "예상 손실 합계"), done, _sum(done))
    b.make("summary", _t("risks", "위험 순위"), [total, *done], {"format": _t("{total} expected in all; {ranked}", "합계 {total}, 큰 순서로 {ranked}"), "args": {"total": _ref(total), "ranked": {"ranked": _pairs(b, done)}}}, DECISION)


def _agenda(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("time in all", "전체 시간"), a, _sum(a))
    b.make("summary", _t("agenda", "회의 순서"), [total, *a], {"format": _t("{total} min: {rows}", "모두 {total}분: {rows}"), "args": {"total": _ref(total), "rows": _rows(b, a)}}, DECISION)


def _roster(b: Build) -> None:
    b.make("summary", _t("roster", "근무표"), b.values["p"], {"format": "{rows}", "args": {"rows": _rows(b, b.values["p"])}}, DECISION)


def _goals(b: Build) -> None:
    done = [b.make(f"s{i}", _in(_t("achieved", "달성률"), name), [g, a], {"if": [{"lte": [_ref(g), 0]}, 0, {"round": [{"div": [{"mul": [_ref(a), 100]}, _ref(g)]}, 1]}]})
            for (i, name), g, a in zip(b.items, b.values["g"], b.values["a"])]
    b.make("summary", _t("progress", "달성 현황"), done, {"format": "{rows}", "args": {"rows": _rows(b, done, ["%"] * len(done))}}, DECISION)


def _payroll(b: Build) -> None:
    """The same sums as a payslip with no overtime, for each person of the list."""
    a, tax = b.values["a"], b.values["tax"][0]
    done = [b.make(f"n{i}", _in(_t("net pay", "실수령액"), name), [x, tax], {"sub": [_ref(x), {"round": {"div": [{"mul": [_ref(x), _ref(tax)]}, 100]}}]})
            for (i, name), x in zip(b.items, a)]
    total = b.make("total", _t("payroll total", "총 인건비"), a, _sum(a))
    net = b.make("net", _t("net pay in all", "실수령액 합계"), done, _sum(done))
    b.make("summary", _t("payroll", "급여 명세"), [total, net, *done], {"format": _t("{total} before tax, {net} after it: {rows}", "세전 합계 {total}, 실수령 합계 {net}: {rows}"),
                                                                     "args": {"total": _ref(total), "net": _ref(net), "rows": _rows(b, done)}}, DECISION)


def _costs(b: Build) -> None:
    b.make("total", _t("total cost", "원가 합계"), b.values["a"], _sum(b.values["a"]), DECISION)


def _sizes(b: Build) -> None:
    done = [b.make(f"s{i}", _in(_t("price of one", "단위 가격"), name, "1" + u), [g, w], {"round": [{"div": [_ref(g), _ref(w)]}, 2]})
            for (i, name), g, w, u in zip(b.items, b.values["g"], b.values["w"], b.units)]
    b.make("summary", _t("comparison", "비교 결과"), done, {"format": _t("{best}; for 1" + b.units[0] + ": {rows}", "{best}. 1" + b.units[0] + "당 {rows}"), "args": {
        "best": {"cheapest": _pairs(b, done)}, "rows": _rows(b, done)}}, DECISION)


def _shopping(b: Build) -> None:
    left = [(name, x, u) for (i, name), x, u in zip(b.items, b.values["a"], b.units) if i not in b.got]
    text = _t("left to buy: {rows}", "살 것 {rows}") if left else _t("everything is bought", "모두 샀음")
    b.make("summary", _t("left to buy", "남은 것"), [*b.values["a"], *b.got.values()], {"format": text, "args": {"rows": {"listed": [[name, _ref(x), u] for name, x, u in left]}} if left else {}}, DECISION)


def _series(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("total", "합계"), a, _sum(a))
    mean = b.make("mean", _t("average", "평균"), [total], {"round": [{"div": [_ref(total), len(a)]}, 2]})
    b.make("summary", _t("summary", "요약"), [total, mean], {"format": _t("{total} in all, {mean} on average", "합계 {total}, 평균 {mean}"), "args": {"total": _ref(total), "mean": _ref(mean)}}, DECISION)


def _measured(b: Build) -> None:
    a = b.values["a"]
    total = b.make("total", _t("total", "합계"), a, _sum(a))
    b.make("summary", _t("summary", "요약"), [total, *a], {"format": _t("{total}" + b.units[0] + " in all: {rows}", "모두 {total}" + b.units[0] + ": {rows}"), "args": {"total": _ref(total), "rows": _rows(b, a, b.units)}}, DECISION)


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
    each: bool = False                          # an item is known by a result of its own, not by what was said of it
    least: int = 2                              # how many items make one


_NONE = _t("", "")
KINDS: Dict[str, Kind] = {
    GPA: Kind(_t("grade average", "학점"), ["학점 계산", "평점", "gpa"], lazy(r"학점|\bgpa\b"), "gw", {"g": _t("grade", "평점"), "w": _t("credits", "학점")}, _NONE, 0,
              lambda b: _weighed(b, _t("grade average", "평균 평점"), False)),
    WEIGHTED: Kind(_t("weighted average", "가중평균"), ["가중평균", "가중 평균", "weighted average"], lazy(r"가중 ?평균|\bweighted (?:average|mean)\b"), "gw",
                   {"g": _t("value", "점수"), "w": _t("weight", "가중치")}, _NONE, None, lambda b: _weighed(b, _t("weighted average", "가중평균"), True)),
    CARD: Kind(_t("scorecard", "평가표"), ["평가표", "채점표", "scorecard"], lazy(r"평가표|채점표|비교 ?평가|\bscore ?card\b"), "vw", {"v": _t("score", "점수"), "w": _t("weight", "가중치")},
               _t(" points", "점"), 0, _card, ranked=True, each=True),
    SCORE: Kind(_t("scores", "점수"), ["점수", "성적", "scores"], lazy(r"점수|성적|\bscores?\b"), "a", {"a": _t("score", "점수")}, _t("", "점"), 0, _scores, ranked=True),
    VOTE: Kind(_t("vote", "투표"), ["투표", "득표", "votes"], lazy(r"투표|득표|\bvotes?\b|\bpoll\b"), "a", {"a": _t("votes", "표")}, _t(" votes", "표"), 0, _votes, moves=True, ranked=True),
    STOCK: Kind(_t("stock", "재고"), ["재고", "stock"], lazy(r"^\W*(?:\w+ )?(?:재고|\bstock|\binventory)(?: ?(?:표|목록|현황|정리|파악|조사|list|table|count))?\W*$"), "a", {"a": _t("stock", "재고")}, _NONE, 0, _stock, moves=True),
    LEDGER: Kind(_t("household ledger", "가계부"), ["가계부", "지출", "수입", "budget"], lazy(r"가계부|살림|생활비|예산|수입.{0,5}지출|\bbudget\b|\bhousehold\b|\bincome and\b"), "a", {"a": _t("amount", "금액")}, _NONE, 0, _ledger),
    FLOW: Kind(_t("cash flow", "현금흐름"), ["현금흐름", "현금 흐름", "cash flow"], lazy(r"현금 ?흐름|\bcash ?flow\b"), "a", {"a": _t("amount", "금액")}, _NONE, None, _flow),
    RECIPE: Kind(_t("recipe", "레시피"), ["레시피", "recipe"], lazy(r"레시피|\brecipe\b|재료 ?목록"), "a", {"a": _t("amount", "기준량"), "y": _t("unit", "단위")}, _NONE, 0, _recipe, each=True),
    PORTFOLIO: Kind(_t("portfolio", "포트폴리오"), ["포트폴리오", "portfolio"], lazy(r"포트폴리오|자산 ?(?:배분|목록|구성)|\bportfolio\b"), "a", {"a": _t("value", "평가액")}, _NONE, 0, _portfolio),
    SUBS: Kind(_t("subscriptions", "구독 목록"), ["구독", "subscriptions"], lazy(r"구독 ?(?:목록|리스트|료|서비스|내역)?\s*$|\bsubscriptions?(?: list)?\s*$"), "a", {"a": _t("monthly price", "월 요금")}, _NONE, 0, _subs, least=1),
    RISK: Kind(_t("risks", "위험 목록"), ["위험", "리스크", "risk", "risks"], lazy(r"위험|리스크|\brisks?\b"), "gw", {"g": _t("damage", "피해"), "w": _t("probability", "확률")}, _NONE, 0, _risks, each=True),
    AGENDA: Kind(_t("agenda", "회의 안건"), ["안건", "agenda"], lazy(r"안건|회의 ?순서|식순|\bagenda\b"), "a", {"a": _t("minutes", "시간")}, _t(" min", "분"), 0, _agenda),
    ROSTER: Kind(_t("roster", "근무표"), ["근무표", "당번표", "당번", "roster"], lazy(r"근무 ?(?:표|일정)|당번|당직|교대 ?표|\b(?:roster|rota|shifts?)\b"), "p", {"p": _t("person", "담당")}, _NONE, 0, _roster),
    GOAL: Kind(_t("goals", "목표"), ["목표 목록", "달성률", "goals"], lazy(r"^\W*(?:[가-힣]+ )?목표(?: ?(?:목록|현황|관리))?\s*$|\b(?:goals|targets|okrs?)\s*$"), "ga", {"g": _t("target", "목표"), "a": _t("now", "현재")}, _t("%", "%"), 0, _goals, ranked=True, each=True, least=1),
    PAY: Kind(_t("payroll", "직원 급여"), ["직원 급여", "인건비", "payroll list"], lazy(r"급여|월급|인건비|급료|\bpayroll\b|\bpayslips\b|\bsalaries\b|\bwages\b"), "a", {"a": _t("base pay", "기본급")}, _NONE, 0, _payroll),
    COST: Kind(_t("cost sheet", "원가표"), ["원가표", "원가", "cost sheet"], lazy(r"원가 ?(?:표|목록|구성|내역)|\bcost (?:sheet|breakdown)\b"), "a", {"a": _t("cost", "비용")}, _NONE, 0, _costs),
    SIZES: Kind(_t("unit prices", "단위 가격 비교"), ["단위 가격", "unit prices"], lazy(r"(?:단위|용량|그램|무게)(?:당|별)? ?(?:가격|단가)|\bunit prices?\b|\bprice per (?:gram|unit|size)\b"), "gw", {"g": _t("price", "가격"), "w": _t("size", "용량"), "y": _t("unit", "단위")}, _NONE, 0, _sizes, each=True),
    SHOPPING: Kind(_t("shopping list", "장보기 목록"), ["장보기", "쇼핑", "shopping"], lazy(r"장 ?보기|장 ?볼|쇼핑 ?(?:목록|리스트)|살 ?(?:것|거)|\b(?:shopping|grocery|groceries)\b"), "a", {"a": _t("quantity", "수량"), "y": _t("unit", "단위")}, _NONE, 0, _shopping, moves=True),
    SERIES: Kind(_t("figures by period", "기간별 기록"), ["매출", "월별", "추세", "sales", "revenue"], lazy(r"매출|판매|방문자|가입자|이용자|주문|실적|월별|분기별|연도별|주별|일별|\b(?:sales|revenue|visitors|signups|users|orders|by (?:month|quarter|year|week|day))\b"), "a", {"a": _t("amount", "금액")}, _NONE, 0, _series),
    MEALS: Kind(_t("meals", "식단"), ["식단", "칼로리", "열량", "calories", "meals"], lazy(r"식단|칼로리|열량|먹은 ?(?:것|거)|\b(?:meals?|calories|food log|diet)\b"), "a", {"a": _t("calories", "열량"), "y": _t("unit", "단위")}, _t(" kcal", "kcal"), 0, _measured),
    WORKOUT: Kind(_t("workout log", "운동 기록"), ["운동", "러닝", "달리기", "workout", "running"], lazy(r"운동|러닝|달리기|걷기|수영|자전거|\b(?:workouts?|runs?|running|exercise|walks?|walking|swimming|cycling)\b"), "a", {"a": _t("amount", "운동량"), "y": _t("unit", "단위")}, _NONE, 0, _measured),
    COMPARE: Kind(_t("comparison", "비교표"), ["비교", "비교표", "comparison"], lazy(r"(?!)"), "v", {"v": _t("value", "값")}, _NONE, None, lambda *args: compare.build(*args)),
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


_MEASURE = lazy(rf"^(?P<name>[^\d:：₩$]{{1,30}}?)\s*[:：]?\s*(?P<n>\d{{1,3}}/\d{{1,3}}|{arith.AMOUNT})\s?(?P<unit>[가-힣]{{1,4}}|[a-z]{{1,9}})?$", re.IGNORECASE)
_MEASURE_FIRST = lazy(r"^(?P<n>\d{1,3}/\d{1,3}|\d[\d,]*(?:\.\d+)?)\s?(?P<unit>k?g|mg|ml|l|cups?|tbsp|tsp|tablespoons?|teaspoons?|oz|lbs?|cloves?|slices?)?\s+(?:of )?(?P<name>[a-z][a-z -]{0,30})$", re.IGNORECASE)
_CHANCE = lazy(rf"^(?P<name>[^\d:：]{{1,30}}?)\s*[:：]?\s*(?:(?:발생 ?)?확률|probability|chance|likelihood)\s*(?:of\s)?(?P<w>\d{{1,3}}(?:\.\d+)?)\s?(?:%|퍼센트|percent)\s*(?:에|and|with)?\s*(?:예상 ?)?(?:피해|손실|손해|영향|비용|damage|impact|loss|cost)(?:액|금액)?\s*(?:of\s)?(?P<g>{_N})\s?(?:원|won)?$", re.IGNORECASE)
_AIM = lazy(rf"^(?P<name>[^\d:：]{{1,30}}?)\s*[:：]?\s*(?:목표|target|goal)\s*(?:of\s)?(?P<g>{_N})\s?(?:[가-힣]{{1,3}}|%|won)?\s*[/(]?\s*(?:현재|지금|실적|now|current(?:ly)?|so far|actual)\s*(?P<a>{_N})\s?(?:[가-힣]{{1,3}}|%|won)?\)?$", re.IGNORECASE)
_SIZE = lazy(rf"^(?P<name>[^:：₩$]{{1,30}}?)\s*[:：]?\s*(?P<w>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>kg|g|mg|ml|l|리터|그램|킬로|개입?|매|장|정|캔|병|롤|pcs|pack|sheets?)(?:에|for|at)?\s*(?P<g>{_N})\s?(?:원|won)?$", re.IGNORECASE)
_SCALE = {"kg": ("g", 1000), "킬로": ("g", 1000), "그램": ("g", 1), "g": ("g", 1), "mg": ("g", 0.001), "l": ("ml", 1000), "리터": ("ml", 1000), "ml": ("ml", 1), "개입": ("개", 1)}
_LONG = lazy(r"^(?P<name>[^\d:：]{1,30}?)\s*[:：]?\s*(?:(?P<h>\d{1,2}(?:\.\d)?)\s?(?:시간|hours?|hrs?|h)(?P<half>\s?반)?)?\s*(?:(?P<m>\d{1,3})\s?(?:분|minutes?|mins?|m))?$", re.IGNORECASE)
_WHO = lazy(r"^(?P<name>(?:[월화수목금토일](?:요일)?|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?|오전|오후|저녁|야간|주간|새벽|아침|점심|낮|밤|morning|afternoon|evening|night|\d{1,2}/\d{1,2}|\d{1,2}월 ?\d{1,2}일)(?:\s(?:오전|오후|저녁|야간|주간|새벽|아침|점심|낮|밤|morning|afternoon|evening|night))?)\s*[:：=]?\s+(?P<p>[^\d,:：]{1,40})$", re.IGNORECASE)
_YEARLY = lazy(r"\s*\(?(?:연간?|매년|1년에?|yearly|annual(?:ly)?|per year|a year)\)?\s*$", re.IGNORECASE)
_SERVES = lazy(r"(?P<n>\d{1,4})\s?(?:인분|명분|명|사람|servings?|people|persons?)|\b(?:for|serves)\s(?P<en>\d{1,4})\b", re.IGNORECASE)
_PERIOD = lazy(r"^(?:\d{1,2}월|\d분기|\d{2,4}년?|\d{1,2}주차?|\d{1,2}일|[월화수목금토일](?:요일)?|(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*|q[1-4]|(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*|week \d+)$", re.IGNORECASE)
_UNIT_OF = {MEALS: lazy(r"^(?:k?cal|kcal|칼로리|킬로칼로리|calories)$"), WORKOUT: lazy(r"^(?:km|m|k|분|시간|회|세트|보|걸음|바퀴|킬로|킬로미터|miles?|mi|min|mins|minutes|hours?|h|reps?|sets?|steps?|laps?)$")}
_PLAIN_ITEM = lazy(r"^[^\d:：₩$?？]{1,30}$")
NEW = (RECIPE, PORTFOLIO, SUBS, RISK, AGENDA, ROSTER, GOAL, COST, SIZES)


def serves(head: str) -> Optional[int]:
    """How many servings the head of a recipe says it is for."""
    m = _SERVES.search(head)
    n = int(m.group("n") or m.group("en")) if m else 0
    return n or None


def _count(text: str) -> Any:
    top, slash, low = text.partition("/")
    if not slash:
        return number(text)
    return round(int(top) / int(low), 4) if int(low) else None


def _entry_of(part: str, kind: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """One item of a kind whose items say more than a name and a number."""
    pat = {RISK: _CHANCE, GOAL: _AIM, AGENDA: _LONG, ROSTER: _WHO, SIZES: _SIZE}.get(kind, _MEASURE)
    m = pat.match(part) or (_MEASURE_FIRST.match(part) if kind in (RECIPE, SHOPPING) else None)
    if not m and kind == SHOPPING and _PLAIN_ITEM.match(part):   # "우유, 계란": one of each
        return " ".join(part.split()), {"a": 1, "y": ""}
    if not m or kind != ROSTER and not re.search(r"[^\W\d_]", m.group("name")):
        return None
    name = " ".join(m.group("name").split())
    if kind == RISK:
        return name, {"g": number(m.group("g")), "w": number(m.group("w"))}
    if kind == GOAL:
        return name, {"g": number(m.group("g")), "a": number(m.group("a"))}
    if kind == ROSTER:
        return name[:1] if re.fullmatch(r"[월화수목금토일]요일", name) else name, {"p": " ".join(m.group("p").split())}
    if kind == AGENDA:
        whole = float(m.group("h") or 0) * 60 + (30 if m.group("half") else 0) + int(m.group("m") or 0)
        return (name, {"a": int(whole) if whole.is_integer() else whole}) if m.group("h") or m.group("m") else None
    unit = (m.group("unit") or "").lower()
    if kind == RECIPE:
        return name, {"a": _count(m.group("n")), "y": unit}
    if kind == SHOPPING:
        return None if re.fullmatch(r"[천만억]?원.*|won|krw|dollars?|usd", unit) else (name, {"a": _count(m.group("n")), "y": unit})
    if kind in _UNIT_OF:
        name = name[:1] if re.fullmatch(r"[월화수목금토일]요일", name) else name
        return (name, {"a": _count(m.group("n")), "y": {"칼로리": "kcal", "cal": "kcal", "calories": "kcal"}.get(unit, unit)}) if _UNIT_OF[kind].match(unit) else None
    unit, times = _SCALE.get(unit, (unit, 1))
    size = number(m.group("w")) * times
    return (name, {"g": number(m.group("g")), "w": int(size) if float(size).is_integer() else size, "y": unit}) if size else None


def entry(part: str, kind: str, count: int) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(name, field -> value) of one item; `count` is how many come before it, for one without a name."""
    part = part.strip(" \t.。!~•·").strip()
    if kind in (AGENDA, WORKOUT, RECIPE, STOCK, LEDGER, SERIES, COST):
        q = quantity.tail(part)
        if q and q.sizes:
            name = part[:q.start].rstrip(" :=：")
            if re.search(r"[^\W\d_]", name) and len(name) <= 30:
                agenda = _LONG.match(part) if kind == AGENDA else None
                plain_agenda = agenda and (agenda.group("h") or agenda.group("m"))
                if kind in (AGENDA, WORKOUT) and not plain_agenda and "time" in q.sizes and q.unit != "m":
                    value = q.sizes["time"] / 60
                    return name, {"a": quantity.scalar(value), **({"y": "분" if re.search("[가-힣]", part) else "min"} if kind == WORKOUT else {})}
                if kind == RECIPE:
                    unit = quantity.measure(q.unit)
                    if unit:
                        size = quantity.into(q, unit)
                        if size is not None and not q.single:
                            return name, {"a": quantity.scalar(size), "y": q.unit}
                if kind == STOCK and "count" in q.sizes:
                    return name, {"a": quantity.scalar(q.sizes["count"])}
        if kind in (LEDGER, SERIES, COST):
            part = numerals.plain(part)
    if kind in (RISK, GOAL, AGENDA, ROSTER, SIZES, RECIPE, SHOPPING, MEALS, WORKOUT):
        return _entry_of(part, kind)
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
    if kind == SERIES and not _PERIOD.match(" ".join(m.group("name").split())):
        return None
    x = number(m.group("n"))
    if kind == SUBS and _YEARLY.search(m.group("name")):  # paid once a year: what a month of it costs
        return _YEARLY.sub("", m.group("name")).strip(), {"a": round(x / 12, 2) if x % 12 else x // 12}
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


__all__ = ["CARD", "KINDS", "NEW", "Build", "Card", "Kind", "card", "entry", "income", "marks"]
