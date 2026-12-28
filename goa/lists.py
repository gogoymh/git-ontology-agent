"""Work made of named items: a quote of several goods, a list of expenses, a bill to share, a schedule of stages.

    견적서: 노트북 3대 개당 150만원, 모니터 5대 개당 30만원
    지출 목록: 점심 12000원, 택시 8500원, 커피 4500원
    정산: 철수 3만원, 영희 5만원, 민수 1만원 냈어. 똑같이 나눠줘
    일정 짜줘: 기획 3일, 개발 10일, 테스트 5일, 시작일 2027-01-04

Each list is work of its own (`list<n>`, n the request that began it). `list<n>.items` is a Constraint claim that names the
items in their order; the values of item i are inputs of it (`.q<i>` quantity, `.u<i>` unit price, `.a<i>` amount, `.d<i>`
days), and each result is a claim that depends on exactly the values it is built on. `ListSkill` reads the claims back into
a spec, as `ownformula` does with formulas, so a correction computes again only what it touches, and why, what-if, limits,
undo and merging are the ones every spec has. An item taken out leaves the list and its own claims stay, so an undo brings
it back as it was."""
from __future__ import annotations

import datetime
import re
import zlib
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, days, i18n, links, listkinds, log, quantity, stages
from .listkinds import KINDS
from .patterns import later, lazy
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, SUPERSEDED, Claim, State, same_value
from .specskill import EXTRA, SpecSkill

_log = log.get("lists")
compare, spoken, terms = later("compare"), later("spoken"), later("terms")

QUOTE, SPENT, SPLIT, PLAN, TABLE = "quote", "spent", "split", "plan", "table"
MAX_ITEMS = 40
MAX_DAYS = 3650
_NAME = lazy(r"list\d+$")
_CLAIM = lazy(r"(list\d+)\.[a-z]+\d*$")
_RESULT = lazy(r"list\d+\.[sberkn]\d+$")   # what is computed for one item, or one category
_ISO = lazy(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


# --- what the results are computed with ---------------------------------------------------------------------------------------
def _transfers(val: Any, lang: str) -> str:
    """[[name, what each paid], ...] -> who sends whom how much, so that all have paid the same."""
    code = str(val[0][2]) if len(val[0]) > 2 else ""   # another currency than won, whose cents count
    ko, share = lang == "ko", sum(x[1] for x in val) / len(val)
    left = [[x[0], x[1] - share] for x in val]
    out: List[str] = []
    while True:
        owes, gets = min(left, key=lambda x: x[1]), max(left, key=lambda x: x[1])
        amount = round(min(-owes[1], gets[1]), 2 if code and code not in ("JPY", "KRW") else None)
        if amount < (0.01 if code else 1) or len(out) > len(val):
            break
        out.append(f"{owes[0]} → {gets[0]} " + (f"{i18n.number(amount)} {code}" if code else f"{amount:,}" + ("원" if ko else "")))
        owes[1] += amount
        gets[1] -= amount
    return ", ".join(out) or ("보낼 돈이 없습니다" if ko else "nobody owes anything")


def _room(val: Any, lang: str) -> str:
    """What is left of a budget, or how far over it is."""
    if lang == "ko":
        return f"예산에서 {i18n.number(val)} 남음" if val >= 0 else f"예산을 {i18n.number(-val)} 넘음"
    return f"{i18n.number(val)} left of the budget" if val >= 0 else f"{i18n.number(-val)} over the budget"


EXTRA.update({"transfers": _transfers, "budget": _room})


# --- the skill of one list ----------------------------------------------------------------------------------------------------
def _t(en: str, ko: str) -> Dict[str, str]:
    return {"en": en, "ko": ko}


_BASIS = {"en": ("weekdays", "calendar days"), "ko": ("평일", "달력일")}
_FIELD = {"q": _t("quantity", "수량"), "u": _t("unit price", "단가"), "a": _t("amount", "금액"), "d": _t("days", "기간"),
          "o": _t("date", "날짜"), "p": _t("person", "담당"), "y": _t("unit", "단위"), "s": _t("subtotal", "소계"), "b": _t("start", "시작"), "e": _t("end", "종료")}
_ALSO = {"q": ("개수", "count", "qty"), "u": ("가격", "price"), "a": ("비용", "cost"), "d": ("일수", "duration", "length")}
_TITLES = {QUOTE: _t("quote", "견적"), SPENT: _t("expenses", "지출 목록"), SPLIT: _t("shared bill", "정산"), PLAN: _t("schedule", "일정"), TABLE: _t("table", "표")}
_TRIGGERS = {QUOTE: ["견적", "청구서", "인보이스", "quote", "quotation", "invoice", "estimate"], SPENT: ["지출", "가계부", "expenses", "expense", "spending"],
             SPLIT: ["정산", "더치페이", "shared bill"], PLAN: ["일정", "스케줄", "schedule", "timeline"], TABLE: ["목록", "the list"]}
_TITLES.update({k: v.title for k, v in KINDS.items()})
_TRIGGERS.update({k: v.triggers for k, v in KINDS.items()})
_NOT_DIGITS = str.maketrans("0123456789", "ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙ")   # a name with digits ("2월") is no number in what is read
_DIGITS = str.maketrans("ⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙ", "0123456789")
CATEGORY = "k"     # `list1.k<crc>`: the sum of the items one category has (see goa.listask)


def field_word(kind: str, field: str) -> Dict[str, str]:
    """What the value `field` of an item is called in a list of this kind."""
    return KINDS[kind].words.get(field) or _FIELD.get(field, {}) if kind in KINDS else _FIELD[field]


def category_id(name: str, category: str) -> str:
    return f"{name}.{CATEGORY}{zlib.crc32(category.lower().encode())}"


def _ref(cid: str) -> Dict[str, str]:
    return {"ref": cid}


def _singular(name: str) -> str:
    return name[:-1] if re.fullmatch(r"[a-z ]{3,}[^s]s", name) else name


def items_name(lang: str) -> str:
    return "항목" if i18n.template_lang(lang) == "ko" else "list of items"


def basis_in(value: Any, lang: str) -> Any:
    """How days are counted ("평일", "calendar days"), in the words of `lang`."""
    for words in _BASIS.values():
        if value in words:
            return _BASIS["ko" if i18n.template_lang(lang) == "ko" else "en"][words.index(value)]
    return value


class ListSkill(SpecSkill):
    """One list, as a spec whose items come from the state."""

    def __init__(self, state: State, name: str, lang: str, more: Sequence[Dict[str, Any]] = ()):
        items = state.get(name + ".items")
        self.kind, _, order = items.source_ref.partition(":")
        self.items: List[Tuple[int, str]] = list(zip(map(int, order.split()), str(items.value).split(", ")))
        self.more = list(more)   # formulas of the user's own that are built on it (see ownformula.LinkedSkill)
        self._prefix, self._from = name + ".", state
        title = _TITLES[self.kind]
        shown = ", ".join(x for _, x in self.items[:3]) + (f" +{len(self.items) - 3}" if len(self.items) > 3 else "")
        inputs, claims = self._spec(state)
        super().__init__({"name": name, "title": {k: f"{v}({shown})" for k, v in title.items()}, "triggers": _TRIGGERS[self.kind],
                          "inputs": inputs, "claims": [*claims, *more]}, lang, name)

    def on(self, state: State) -> "ListSkill":
        """The skill of this list as `state` has it: an item may have come or gone. What was computed from other items is
        marked invalid on `state`."""
        now = state.get(self._prefix + "items")
        if now is None:
            return self
        skill = self
        if (now.value, now.source_ref) != getattr(self, "_as", None) or self._shape(state) != self._shaped:
            skill = ListSkill(state, self.name, self.lang, self.more)
        for c in state:  # a result of an item that is gone, or of a category no item has: it comes back as one to compute
            if c.id not in skill.work and c.status != SUPERSEDED and _RESULT.match(c.id) and c.id.startswith(self._prefix):
                c.status, c.depends_on = SUPERSEDED, []
        off = [cid for cid, w in skill.work.items() if state.get(cid) is not None and state.get(cid).status != INVALID
               and set(state.get(cid).depends_on) != set(w.get("depends_on", []))]
        for cid in off:
            state.get(cid).status = INVALID
        if off:
            state.invalidate(off)
        skill.peers = self.peers  # type: ignore[method-assign]
        links.heal(skill, state)
        return skill

    @property
    def takes_amounts(self) -> bool:
        """Whether an item can be an amount on its own."""
        return self.kind in (QUOTE, SPENT, TABLE, listkinds.LEDGER)

    @property
    def _TITLE_WORDS(self) -> List[str]:
        return [str(v) for v in _TITLES[self.kind].values()]

    @property
    def unit(self) -> str:
        """What an amount of an item is counted in, after the number: "점", " days"."""
        word = "ko" if i18n.template_lang(self.lang) == "ko" else "en"
        return KINDS[self.kind].unit[word] if self.kind in KINDS else {"ko": "일", "en": " days"}[word] if self.kind == PLAN else ""

    def categories(self) -> Dict[int, str]:
        """Item number -> the category it was put in."""
        got = {i: self._from.get(f"{self._prefix}c{i}") for i, _ in self.items}
        return {i: str(c.value) for i, c in got.items() if c is not None and c.value}

    def _has_terms(self, state: State) -> bool:
        """Whether an item of the quote has a discount or another term of its own (see goa.terms)."""
        return self.kind == QUOTE and any(cid.startswith((self._prefix + "cut", self._prefix + "novat", self._prefix + "free")) and "#" not in cid for cid in state.claims)

    def _shape(self, state: State) -> List[str]:
        p, held = self._prefix, state.claims
        return [f for i, _ in self.items for f in "quadgwpoy" if f"{p}{f}{i}" in held] + [
            f"{c.id}={c.value}" for cid, c in held.items() if cid.startswith(p) and (
                cid.startswith((p + "c", p + "less")) and "#" not in cid or re.search(r"\.got\d+$", cid) or cid == p + "budget" and c.status != SUPERSEDED)] + (
                stages.shape(state, self._prefix, self.items) if self.kind == PLAN else terms.shape(state, self._prefix, self.items) if self._has_terms(state) else [])

    def _spec(self, state: State) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        p, kind = self._prefix, self.kind
        items = state.get(p + "items")
        self._as, self._shaped = (items.value, items.source_ref), self._shape(state)
        inputs: List[Dict[str, Any]] = []
        claims: List[Dict[str, Any]] = []

        def ask(field: str, i: int, name: str, **more: Any) -> str:
            called = field_word(kind, field)
            low = name.lower().translate(_NOT_DIGITS)
            words = [f"{n} {w}" for n in dict.fromkeys((low, _singular(low))) for w in (*called.values(), *_ALSO.get(field, ()))]
            if field in "adg" and not (self.kind == listkinds.GOAL and field == "g") and self.kind != listkinds.SIZES:
                words = [low, _singular(low), *words]
            y = state.get(f"{p}y{i}")
            if y is not None and y.value and field != "g":
                called = {k: f"{w}({y.value})" for k, w in called.items()}
            inputs.append({"id": f"{p}{field}{i}", "type": ASSUMPTION, "label": {k: f"{name} {w}" for k, w in called.items()},
                           "parse": "number", "keywords": list(dict.fromkeys(words)), "min": 0, **more})
            return f"{p}{field}{i}"

        def make(cid: str, label: Dict[str, str], deps: List[str], value: Any, type_: str = FINDING) -> str:
            claims.append({"id": p + cid, "type": type_, "label": label, "depends_on": deps, "value": value})
            return p + cid

        def label(name: str, field: str) -> Dict[str, str]:
            return {k: f"{name} {w}" for k, w in _FIELD[field].items()}

        if kind == PLAN:
            stages.build(state, p, self.items, inputs, ask, make, [*_BASIS["en"], *_BASIS["ko"]], MAX_DAYS)
            return inputs, claims
        if kind in KINDS:
            self._of_kind(state, inputs, ask, make)
            self._sums(state, make)
            return inputs, claims
        code = [p + "currency"] if kind == QUOTE and state.get(p + "currency") is not None and state.get(p + "currency").status != SUPERSEDED else []
        whole_won = (lambda e: {"cash": [e, _ref(code[0])]}) if code else (lambda e: {"round": e})
        if code:
            inputs.append({"id": code[0], "type": CONSTRAINT, "label": _t("currency", "통화"), "parse": "choice", "options": ["USD", "EUR", "JPY", "CNY", "GBP", "KRW"]})
        parts_of = []
        for i, name in self.items:
            if state.get(f"{p}q{i}") is not None:
                q, u = ask("q", i, name, max=10 ** 9), ask("u", i, name, max=10 ** 12)
                parts_of.append(make(f"s{i}", {k: f"{name} {w}" for k, w in _FIELD["s"].items()}, [q, u, *code], whole_won({"mul": [_ref(q), _ref(u)]})))
            else:
                parts_of.append(ask("a", i, name, max=10 ** 12, **({"min": -10 ** 12} if refund(name) else {})))
        said, bare = self._terms(state, inputs, make, parts_of) if self._has_terms(state) else ([], [])
        whole = {"sum": [_ref(x) for x in parts_of]}
        if kind == SPLIT:
            if state.get(p + "currency") is not None:
                code = [p + "currency"]
                inputs.append({"id": code[0], "type": CONSTRAINT, "label": _t("currency", "통화"), "parse": "choice", "options": ["USD", "EUR", "JPY", "CNY", "GBP", "KRW"]})
            total = make("total", _t("total", "합계"), parts_of, whole)
            share = make("share", _t("share per person", "1인당 금액"), [total, *code], {"cash": [{"div": [_ref(total), len(self.items)]}, _ref(code[0])]} if code else {"round": {"div": [_ref(total), len(self.items)]}})
            sent = make("transfers", _t("transfers", "보낼 돈"), [*parts_of, *code], {"transfers": [[name, _ref(x), *([_ref(code[0])] if code else [])] for (_, name), x in zip(self.items, parts_of)]})
            make("summary", _t("who pays whom", "정산 결과"), [share, sent, *code], {"format": _t("{share} each: {sent}", "1인당 {share}, {sent}") if code else _t("₩{share} each: {sent}", "1인당 ₩{share}, {sent}"),
                 "args": {"share": {"money": [_ref(share), _ref(code[0])]} if code else _ref(share), "sent": _ref(sent)}}, DECISION)
            _log.debug("split among %d, share %s", len(self.items), share)
        elif kind == QUOTE:
            inputs.append({"id": p + "discount", "type": ASSUMPTION, "label": _t("discount", "할인율"), "parse": "number", "unit": "%", "keywords": ["discount", "할인율", "할인", "%"], "min": 0, "max": 100})
            inputs.append({"id": p + "vat", "type": ASSUMPTION, "label": _t("VAT", "부가세율"), "parse": "number", "unit": "%", "keywords": ["vat", "tax", "부가세율", "부가세"], "min": 0, "max": 100})
            total = make("sum", _t("subtotal", "소계 합"), parts_of, whole)
            by: Any = whole_won({"div": [{"mul": [_ref(total), _ref(p + "discount")]}, 100]})
            less = [c for c in (p + "less", p + "lesstotal") if state.get(c) is not None and state.get(c).status != SUPERSEDED]
            for c, words in ((p + "less", _t("money discount", "금액 할인")), (p + "lesstotal", _t("discount on the total", "합계 할인"))):
                if c in less:
                    inputs.append({"id": c, "type": CONSTRAINT, "label": words, "parse": "number", "currency": "KRW", "keywords": [*words.values()], "min": 0, "max": 10 ** 12})
            off = make("off", _t("discount amount", "할인액"), [total, p + "discount", *code, *(x for x in less if x == p + "less")], {"sum": [by, _ref(p + "less")]} if p + "less" in less else by)
            net = make("net", _t("net amount", "공급가액"), [total, off], {"sub": [_ref(total), _ref(off)]})
            taxed: Any = _ref(net)
            if bare:   # the discount of the whole quote takes its part of what bears no VAT too
                taxed = {"sub": [taxed, {"round": {"div": [{"mul": [{"sum": [_ref(x) for x in bare]}, {"sub": [100, _ref(p + "discount")]}]}, 100]}}]}
            tax = make("tax", _t("tax amount", "세액"), [net, p + "vat", *code, *([*bare, p + "discount", *(x for x, _, _ in said if ".novat" in x)] if bare else [])], whole_won({"div": [{"mul": [taxed, _ref(p + "vat")]}, 100]}))
            whole = {"sum": [_ref(net), _ref(tax)]}
            make("total", _t("grand total", "합계 금액"), [net, tax, *(x for x in less if x == p + "lesstotal")], {"sub": [whole, _ref(p + "lesstotal")]} if p + "lesstotal" in less else whole)
            coin = "" if code else "₩"
            args = {"net": {"money": [_ref(net), _ref(code[0])]} if code else _ref(net), "total": {"money": [_ref(p + "total"), _ref(code[0])]} if code else _ref(p + "total"), **{f"t{k}": _ref(x) for k, (x, _, _) in enumerate(said)}}
            told = {lang: " (" + ", ".join(w[lang].replace("{}", f"{{t{k}}}") for k, (_, _, w) in enumerate(said)) + ")" if said else "" for lang in ("en", "ko")}
            make("summary", _t("quote summary", "견적 요약"), [net, p + "total", *code, *(x for x, _, _ in said)],
                 {"format": _t(coin + "{net} before VAT, " + coin + "{total} with VAT" + told["en"], "공급가액 " + coin + "{net}, 부가세 포함 " + coin + "{total}" + told["ko"]), "args": args}, DECISION)
        else:
            make("total", _t("total", "총액" if kind == TABLE else "합계"), parts_of, whole, DECISION)
        if kind == SPENT:
            self._of_budget(state, inputs, make)
        self._sums(state, make)
        return inputs, claims

    def _terms(self, state: State, inputs: List[Dict[str, Any]], make: Any, parts_of: List[str]) -> Tuple[List[Tuple[str, int, Dict[str, str]]], List[str]]:
        """What each item costs under its own terms goes into `parts_of`; the terms, for the summary, and the costs without VAT."""
        p = self._prefix
        said: List[Tuple[str, int, Dict[str, str]]] = []
        bare: List[str] = []
        for k, (i, name) in enumerate(self.items):
            shown, cost, deps = name.replace("{", "").replace("}", ""), _ref(parts_of[k]), [parts_of[k]]
            if terms.held(state, p, "free", i) is not None and state.get(f"{p}u{i}") is not None:
                free = f"{p}free{i}"
                inputs.append({"id": free, "type": ASSUMPTION, "label": terms.names("free", i, self.items), "parse": "number", "keywords": [w.lower() for w in terms.names("free", i, self.items).values()], "min": 0, "max": 10 ** 9})
                cost = {"mul": [{"max": [0, {"sub": [_ref(f"{p}q{i}"), _ref(free)]}]}, _ref(f"{p}u{i}")]}
                deps = [f"{p}q{i}", f"{p}u{i}", free]
                said.append((free, i, _t(f"{shown}: {{}} free", f"{shown} {{}}개 무료")))
            if terms.held(state, p, "cut", i) is not None:
                cut = f"{p}cut{i}"
                inputs.append({"id": cut, "type": ASSUMPTION, "label": terms.names("cut", i, self.items), "parse": "number", "unit": "%", "keywords": [w.lower() for w in (*terms.names("cut", i, self.items).values(), f"{name} 할인")], "min": 0, "max": 100})
                cost, deps = {"round": {"div": [{"mul": [cost, {"sub": [100, _ref(cut)]}]}, 100]}}, [*deps, cut]
                said.append((cut, i, _t(f"{shown}: {{}}% off", f"{shown} {{}}% 할인")))
            if len(deps) > 1:
                parts_of[k] = make(f"n{i}", _t(f"{name} after its terms", f"{name} 조건 반영 금액"), deps, cost)
            if terms.held(state, p, "novat", i) is not None:
                free_of = f"{p}novat{i}"
                inputs.append({"id": free_of, "type": CONSTRAINT, "label": terms.names("novat", i, self.items), "parse": "choice", "options": [*terms.EXEMPT.values()]})
                bare.append(parts_of[k])
                said.append((free_of, i, _t(f"{shown}: {{}}", f"{shown} {{}}")))
        return said, bare

    def _of_budget(self, state: State, inputs: List[Dict[str, Any]], make: Any) -> None:
        """What is left of the budget the user gave the list."""
        p = self._prefix
        if state.get(p + "budget") is None:
            return
        inputs.append({"id": p + "budget", "type": CONSTRAINT, "label": _t("budget", "예산"), "parse": "number", "keywords": ["budget", "예산"], "min": 0, "max": 10 ** 12})
        left = make("left", _t("left of the budget", "남은 예산"), [p + "budget", p + "total"], {"sub": [_ref(p + "budget"), _ref(p + "total")]})
        make("room", _t("budget", "예산 대비"), [left], {"budget": _ref(left)}, DECISION)

    def _of_kind(self, state: State, inputs: List[Dict[str, Any]], ask: Any, make: Any) -> None:
        """The values and results of a list whose kind is a row of `listkinds.KINDS`."""
        kind, p = KINDS[self.kind], self._prefix
        values: Dict[str, List[str]] = {f: [] for f in kind.fields}
        base = state.get(p + "base")
        if self.kind == listkinds.RECIPE:
            inputs.append({"id": p + "serves", "type": ASSUMPTION, "label": _t("servings", "인분"), "parse": "number", "keywords": ["servings", "serves", "인분"], "min": 0.5, "max": 10000})
            values["serves"] = [p + "serves"]
        if self.kind == listkinds.PAY:
            inputs.append({"id": p + "tax", "type": ASSUMPTION, "label": _t("income tax rate (%)", "소득세율(%)"), "parse": "number", "unit": "%", "keywords": ["tax", "세율"], "min": 0, "max": 100})
            values["tax"] = [p + "tax"]
        self.criteria = []
        crit = state.get(p + "crit")
        if crit is not None:
            self.criteria = list(enumerate(str(crit.value).split(", "), 1))
            for i, name in self.items:
                for j, of in self.criteria:
                    label = f"{name} {of}"
                    if self.kind == listkinds.COMPARE and state.get(f"{p}v{i}x{j}") is None:
                        continue
                    inputs.append({"id": f"{p}v{i}x{j}", "type": ASSUMPTION, "label": _t(label, label), "parse": "number", "keywords": [label.lower().translate(_NOT_DIGITS)], "min": 0})
                    values["v"].append(f"{p}v{i}x{j}")
            for j, of in self.criteria if self.kind != listkinds.COMPARE else ():
                inputs.append({"id": f"{p}w{j}", "type": ASSUMPTION, "label": {k: f"{of} {w}" for k, w in kind.words["w"].items()}, "parse": "number", "unit": "%",
                               "keywords": [f"{of} {w}".lower() for w in kind.words["w"].values()] + [of.lower()], "min": 0, "max": 1000})
                values["w"].append(f"{p}w{j}")
        else:
            for i, name in self.items:
                for f in kind.fields:
                    if f == "p":
                        who = {k: f"{name} {w}" for k, w in field_word(self.kind, f).items()}
                        inputs.append({"id": f"{p}p{i}", "type": ASSUMPTION, "label": who, "parse": "choice", "options": [str(state.get(f"{p}p{i}").value)]})
                        values["p"].append(f"{p}p{i}")
                        continue
                    more: Dict[str, Any] = {"max": 10 ** 12}
                    if f != "w" and kind.low is None:
                        more["min"] = -10 ** 12
                    if f == "w" and self.kind in (listkinds.WEIGHTED, listkinds.RISK):
                        more["unit"] = "%"
                    values[f].append(ask(f, i, name, **more))
        got = {i: f"{p}got{i}" for i, _ in self.items if state.get(f"{p}got{i}") is not None and state.get(f"{p}got{i}").status == CONFIRMED}
        for i, name in self.items:
            if i in got:
                inputs.append({"id": got[i], "type": ASSUMPTION, "label": _t(f"{name} bought", f"{name} 구입"), "parse": "choice", "options": [str(state.get(got[i]).value)]})
        if self.kind == listkinds.SUBS:
            self._of_budget(state, inputs, make)
        kind.build(listkinds.Build(self.items, values, lambda cid, label, deps, value, type_=FINDING: make(cid, label, deps, value, type_), self.criteria,
                                   str(state.get(p + "units").value).split(", ") if self.kind == listkinds.COMPARE and state.get(p + "units") is not None else [str(c.value) if c is not None else "" for i, _ in self.items for c in [state.get(f"{p}y{i}")]], base.value if base is not None else 1, got))

    def _sums(self, state: State, make: Any) -> None:
        """One claim for each category: the sum of its items, built on them and on what puts them there."""
        of = self.categories()
        for category in dict.fromkeys(of.values()):
            rows = [(i, cid) for i in of if of[i] == category for cid in [self._amount_id(state, i)] if cid]
            if rows:
                make(category_id(self.name, category).partition(".")[2], _t(f"{category} total", f"{category} 합계"), [x for i, cid in rows for x in (cid, f"{self._prefix}c{i}")],
                     {"sum": [_ref(cid) for _, cid in rows]})

    def _amount_id(self, state: State, i: int) -> str:
        """The claim that is the amount of item `i`: its subtotal, else the value it was given."""
        p = self._prefix
        if state.get(f"{p}q{i}") is not None or self.kind in KINDS and KINDS[self.kind].each:
            return f"{p}s{i}"
        return next((f"{p}{f}{i}" for f in "adg" if state.get(f"{p}{f}{i}") is not None), "")

    # what a message says of it
    def _clear(self, text: str) -> str:
        """`text` with the value of an item said in full: "모니터를 4대로" is "모니터 수량를 4로"."""
        if self.kind == listkinds.CARD:
            return self._clear_card(text)
        if self.kind == PLAN:
            work, every = _BASIS["ko" if i18n.template_lang(self.lang) == "ko" else "en"]
            text = _WEEKDAYS.sub(work, dates(text))
            text = re.sub(r"달력(?:일)?|주말(?:도)? ?포함|\b(?:calendar days|every day|including weekends)\b", every, text)
        if self.kind == listkinds.RECIPE:  # "Make it for 6"
            text = re.sub(r"\bfor (\d{1,4})\b(?: people| persons| servings)?", r"servings \1", text, flags=re.IGNORECASE)
        if self.kind == listkinds.AGENDA:  # "1시간 15분으로"
            text = re.sub(r"(?<!\d)(\d{1,2})\s?(?:시간|hours?)(\s?반)?(?:\s?(\d{1,2})\s?(?:분|min(?:ute)?s?))?", lambda m: f"{int(m.group(1)) * 60 + (30 if m.group(2) else 0) + int(m.group(3) or 0)}분", text)
        t = text.lower()
        spots: List[Tuple[int, int, int, str]] = []
        for i, name in sorted(self.items, key=lambda x: -len(x[1])):
            for n in dict.fromkeys((name.lower(), _singular(name.lower()))):
                edge = (r"(?<![a-z])", r"(?![a-z])") if n.isascii() else ("", "")
                for m in re.finditer(edge[0] + re.escape(n) + edge[1], t):
                    if not any(a < m.end() and m.start() < b for a, b, _, _ in spots):
                        spots.append((m.start(), m.end(), i, name))
        spots.sort()
        out, last = [], 0
        for k, (a, b, i, name) in enumerate(spots):
            stop = spots[k + 1][0] if k + 1 < len(spots) else len(t)
            seg = text[b:stop]
            named = re.match(r"(?:의|'s)?\s*(수량|개수|단가|가격|금액|비용|소계|기간|일수|시작|종료|quantity|qty|count|unit price|price|amount|cost|subtotal|days|duration|start|end)", seg.lower())
            out.append(text[last:a])
            last = stop
            field = named.group(1) if named else ""
            m = _VALUE.search(seg)
            if self.kind == PLAN:
                if m and m.group("unit") and re.match(r"주|week", m.group("unit").strip().lower()):
                    days = arith.amount(m.group("n")) * (5 if self._weekdays else 7)
                    seg = seg[:m.start()] + f"{days:g}" + seg[m.end():]
                elif m:
                    seg = seg[:m.end("n")] + seg[m.end():]
                out.append(name + ("" if named else " " + _FIELD["d"]["ko"]) + seg if m else text[a:b] + seg)
                continue
            if f"{self._prefix}q{i}" not in self._items:
                out.append((name.translate(_NOT_DIGITS) if m else text[a:b]) + _uncounted(seg))
                continue
            money = bool(m and (re.match(r"\s?(?:원|won|krw)", (m.group("unit") or "").lower()) or re.search(r"[천만억km]$|[₩$]", m.group().strip().lower())))
            count = bool(m and m.group("unit") and not money and not re.match(r"\s?(?:%|퍼센트|percent)", m.group("unit")))
            asked = re.match(r"(?:[은는이가을를])?\s*(?:최대|최소)?\s*(?:몇\s?\S|(?P<much>얼마))", seg) if not m and not field else None
            if not m and not field and re.search(r"[두세네\d]\s?배|절반|\bdoubl|\bhal[fv]|\btripl", t):
                asked = re.match("()(?P<much>x)?", "")
            if asked:
                out.append(name + (" 단가" if asked.group("much") else " 수량") + seg)
                continue
            if m and not field:
                percent = bool(re.match(r"\s?(?:%|퍼센트|percent)", (m.group("unit") or "")))
                field = "단가" if money or percent or not count and arith.amount(m.group("n")) >= 1000 else "수량"
                seg = " " + field + seg
            seg = _uncounted(seg)
            out.append((name if m else text[a:b]) + seg)
        return "".join(out) + text[last:]

    def _clear_card(self, text: str) -> str:
        """"가중치를 가격 40%, 품질 60%로" is "가격 가중치 40%, 품질 가중치 60%로"; "A업체 가격 8점, 품질 7점" is said for each."""
        t, vendor, weights = text.lower(), "", bool(re.search(r"가중치|비중|\bweight", text.lower()))
        spots = sorted((m.start(), m.end(), kind, name) for kind, names in (("v", [x for _, x in self.items]), ("c", [x for _, x in self.criteria]))
                       for name in names for m in re.finditer(re.escape(name.lower()), t))
        out, last = [], 0
        for a, b, kind, name in spots:
            if a < last:
                continue
            out.append(text[last:a])
            last = b
            if kind == "v":
                vendor = name.translate(_NOT_DIGITS)
                continue
            out.append(f"{name} {listkinds.KINDS[self.kind].words['w']['ko']}" if weights or not vendor else f"{vendor} {name}")
        rest = "".join(out) + text[last:]
        if self.kind == listkinds.COMPARE:
            return rest
        return re.sub(r"^\W*(?:가중치|비중|weights?)(?:을|를|은|는)?\s*", "", rest) if weights else rest

    @property
    def _weekdays(self) -> bool:
        return getattr(self, "_basis", "") in ("weekdays", "평일")

    def _numbers(self, t: str) -> Any:
        return super()._numbers(_ISO.sub(lambda m: "_" * len(m.group()), t) if self.kind == PLAN else t)

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        self._seen(state)
        got = super().interpret(self._clear(text), "probe" if req == "probe" else req, state, at)
        back = {f"{self._prefix}a{i}" for i, name in self.items if self.kind == SPENT and refund(name)}
        for c in got:
            if c.id in back and type(c.value) in (int, float):
                c.value = -abs(c.value)
        return got

    def refused(self, text: str, state: Optional[State] = None) -> List[str]:
        if state is not None:
            self._seen(state)
        return [x.translate(_DIGITS) for x in super().refused(self._clear(text), state)]

    def percent_doubt(self, text: str, state: State) -> Any:
        return super().percent_doubt(self._clear(text), state)

    def blamed(self, text: str) -> List[str]:
        return super().blamed(self._clear(text))

    def unplaced(self, text: str, state: State) -> List[str]:
        return [x.translate(_DIGITS) for x in super().unplaced(self._clear(text), state)]

    def _seen(self, state: State) -> None:
        c = state.get(self._prefix + "basis")
        self._basis = c.value if c is not None else ""

    def names(self, cid: str) -> List[str]:
        if cid == self._prefix + "items":
            return ["항목", "items"]
        if not cid.startswith(self._prefix) and cid not in self.work and cid not in self._items:
            return []   # a claim of other work: a long conversation has many
        out = super().names(cid)
        if cid == self._prefix + "total" and self.kind in KINDS:
            out = [*out, *(w for w in ("합계", "총액", "총합", "total") if w not in out)]
        if self.kind == PLAN and not out and self._from.get(cid) is not None and re.fullmatch(re.escape(self._prefix) + r"(?:(?:with|lag)\d+|finish)", cid):
            return [self._from.get(cid).label]  # a dependence of a stage is no input, and can be taken back like one
        m = re.fullmatch(re.escape(self._prefix) + r"([auqsgc])(\d+)", cid)
        if m and m.group(1) == "s" and self.kind == listkinds.CARD:
            name = dict(self.items).get(int(m.group(2)), "")
            return [*out, f"{name} 점수", f"{name} 총점"] if self.lang == "ko" else [*out, f"{name} score"]
        if m and m.group(1) == "c":
            name = dict(self.items).get(int(m.group(2)), "")
            return [f"{name} 분류", f"{name} category"] if name and self._from.get(cid) is not None else []
        if m:
            name = dict(self.items).get(int(m.group(2)), "")
            alone = m.group(1) == "s" if self.kind in KINDS and KINDS[self.kind].each else m.group(1) in "asg"
            out = [n for n in out if " " in n] + ([name] if name and alone else [])
            out += [f"{name} {w}" for w in _ALSO.get(m.group(1), ()) if name and f"{name} {w}" not in out]
        return out

    def _number_words(self, item: Dict[str, Any]) -> List[str]:
        return [w for w in super()._number_words(item) if w not in ("수량", "단가", "금액", "기간", "quantity", "unit", "price", "unit price", "amount", "days")]

    # answers about its items
    def amounts(self, state: State) -> List[Tuple[str, str, Any]]:
        """(claim id, name, amount) of each item, in order."""
        out = []
        for i, name in self.items:
            cid = self._amount_id(state, i)
            if cid and state.get(cid) is not None:
                out.append((cid, name, state.get(cid).value))
        return out


_VALUE = lazy(rf"[₩$]?(?P<n>{arith.AMOUNT})(?P<unit>\s?(?:%|퍼센트|percent|원|won\b|krw\b|개월|개|대|명|장|권|병|잔|박스|세트|벌|켤레|자루|통|팩|봉지|마리|그루|건|회|시간|분|minutes?\b|mins?\b|k?g\b|ml\b|그램|컵|큰술|작은술|스푼|일|주(?:일)?|점|표|학점|points?\b|votes?\b|credits?\b|units?\b|pcs\b|pieces?\b|sets?\b|boxes\b|days?\b|weeks?\b))?", re.IGNORECASE)


def _uncounted(seg: str) -> str:
    """`seg` without what its first number is counted in ("4대로" is "4로"); a percentage stays one."""
    m = _VALUE.search(seg)
    if not m or not m.group("unit") or re.match(r"\s?(?:%|퍼센트|percent)", m.group("unit")):
        return seg
    after = seg[m.end("unit"):]
    return seg[:m.start("unit")] + (" " if after[:1] in tuple("만천백십억조") else "") + after   # "4분만" is 4, and not 40,000


def _braced(name: str) -> str:
    return name.replace("{", "").replace("}", "")


def names_on(state: State) -> List[str]:
    """The lists `state` holds: "list1", "list4"."""
    return [c.id[:-6] for c in state if c.id.endswith(".items") and _NAME.match(c.id[:-6]) and c.value and c.source_ref]


def skills(states: Sequence[State], lang: str) -> List[ListSkill]:
    """The skill of every list on `states`, each as the state that changed it last has it."""
    best: Dict[str, State] = {}
    for s in states:
        for name in names_on(s):
            if name not in best or s.get(name + ".items").at >= best[name].get(name + ".items").at:
                best[name] = s
    out = []
    for name in sorted(best, key=lambda n: int(n[4:])):
        try:
            out.append(ListSkill(best[name], name, lang))
        except (ValueError, KeyError) as e:  # a state edited by hand
            _log.error("%s cannot be read: %s", name, e)
    return out


def signature(states: Sequence[State]) -> Tuple[Any, ...]:
    kept = lambda c: c.id.endswith((".items", ".crit", ".base", ".budget")) or re.search(r"\.[py]\d+$", c.id) or re.search(r"\.c\d+$", c.id)  # noqa: E731 - what its spec is made of
    return tuple((c.id, c.value if kept(c) else "", c.source_ref if kept(c) else "", c.at if kept(c) else 0)
                 for s in states if "\nlist" in "\n" + "\n".join(s.claims) for cid, c in s.claims.items() if cid.startswith("list") and _CLAIM.match(c.id) and "#" not in c.id)


# --- reading a list -----------------------------------------------------------------------------------------------------------
class Item(NamedTuple):
    name: str
    q: Any = None
    u: Any = None
    a: Any = None
    d: Any = None
    g: Any = None          # a grade or a value that is weighed, and its weight
    w: Any = None
    p: Any = None          # who does it
    y: Any = None          # what it is counted in
    o: Any = None          # the day it was, as 2026-12-02
    unclear: str = ""      # its words, when they can mean each or all together


class Read(NamedTuple):
    kind: str
    items: List[Item]
    options: Dict[str, Any]      # "discount", "vat", "start", "finish", "basis"
    unread: List[str]            # parts with a number that are no item
    card: Optional[listkinds.Card] = None
    base: Optional[int] = None   # how many servings a recipe is for


_COLON = lazy(r"^(?P<head>(?:[^:：\n\d]|\d{1,4}(?=\s?(?:인분|명분|명|servings?|people)|\s*[:：])){1,40})[:：\n]\s*(?P<body>.+)$", re.DOTALL)
_LINE = lazy(r"^(?P<head>[^.\d,\n]{1,40}?(?:줘|주세요|please))[.\s]+(?P<body>.+)$", re.DOTALL)
_KINDS = ((PLAN, lazy(r"일정|스케줄|\bschedule\b|\btimeline\b|\bproject plan\b")), (SPLIT, lazy(r"(?<!경비 )(?<!비용 )(?<!지출 )정산|더치 ?페이|n ?빵|\bsplit\b|\bsettle\b|\bshared? (?:bill|costs?)\b")),
          (QUOTE, lazy(r"견적|청구서|인보이스|\bquot(?:e|ation)\b|\binvoice\b|\bestimate\b")),
          (SPENT, lazy(r"지출|비용 ?목록|가계부|영수증|장보기|경비|쓴 ?돈|구매 ?목록|\bexpenses?\b|\bspending\b|\bspent\b|\bshopping list\b|\bcosts\b")),
          (TABLE, lazy(r"^\W*표|표로|목록|\btable\b|\blist\b")))
_OTHER_WORK = lazy(r"출장|여행|스프린트|회의|\btrip\b|\btravel\b|\bsprint\b|\bmeeting\b|콘텐츠|\bcontent\b")
_PART = lazy(r",(?!\d)|[;\n]+|\.(?=\s|$)|\s(?:그리고|and)\s", re.IGNORECASE)
_COUNT = r"(?:개|대|명|장|권|병|잔|박스|세트|벌|켤레|자루|통|팩|봉지|마리|그루|건|회|시간|채|캔|포기|송이|묶음|다발|롤|쌍|units?|pcs|pieces?|sets?|boxes)"
_A = rf"[₩$]?(?:{arith.AMOUNT})\s?(?:원|won\b|krw\b|dollars?\b)?"
_EACH = r"(?:개당|대당|하나당|한 ?[개대병장권잔]에?|명당|장당|권당|병당|잔당|박스당|세트당|각각|각|단가|each|apiece|@|at|per \w+)"
_ALL_OF = r"(?:총액?|합계|모두(?: ?합(?:쳐|해)서?)?|전부|합쳐서?|합해서?|total(?: of)?|in total|altogether)"
_LEAD_NAME = r"(?P<name>[^\d:：₩$]{1,40}?)"
_KO_ITEM = lazy(rf"^{_LEAD_NAME}\s*[:：]?\s*(?P<q>\d[\d,]*(?:\.\d+)?)\s?{_COUNT}\s*(?:에|를|을|x|X|×|\*|-)?\s*(?P<e1>{_EACH}|{_ALL_OF})?\s*(?:은|는|이|가|에)?\s*(?P<p>{_A})(?:짜리)?\s*(?P<e2>씩|{_EACH}|{_ALL_OF})?$", re.IGNORECASE)
_KO_PRICE_FIRST = lazy(rf"^{_LEAD_NAME}\s*[:：]?\s*(?:{_EACH}\s*)?(?P<p>{_A})(?:짜리|씩|에)?\s*(?:x|X|×|\*)?\s*(?<!\d)(?P<q>\d[\d,]*)\s?{_COUNT}$", re.IGNORECASE)
_EN_ITEM = lazy(rf"^(?P<q>\d[\d,]*(?:\.\d+)?)\s*(?:x\s+)?{_LEAD_NAME}\s+(?:(?P<e1>at|@|for|x|of)\s*)?(?P<p>{_A})\s*(?P<e2>{_EACH}|{_ALL_OF})?$", re.IGNORECASE)
_AMOUNT = lazy(rf"^{_LEAD_NAME}\s*(?:[:：=]|에|이|가|은|는|으로|로|\bpaid|\bspent|\bput in|\bfor|\bwas|\bis)?\s*(?P<p>{_A})\s*(?:을|를)?\s*(?:냈\w*|썼\w*|결제\w*|지출\w*|지불\w*|paid|spent)?$", re.IGNORECASE)
_STAGE = lazy(r"^(?P<name>[^\d:：]{1,40}?)\s*[:：]?\s*(?:for\s+)?(?P<d>\d{1,4}(?:\.\d)?)\s?(?P<unit>일간?|주(?:일|간)?|days?|weeks?)(?:\s*(?:동안|걸려|소요))?$", re.IGNORECASE)
_FINISH = lazy(r"종료|마감|까지|끝|완료|역산|거꾸로|납기|\b(?:end|finish|done|due|by|deadline|backwards?)\b")
_START = lazy(r"시작|부터|착수|\bstart(?:s|ing)?\b|\bfrom\b|\bbegin")
_WEEKDAYS = lazy(r"평일|영업일|주말(?:은|을)? ?(?:제외|빼)|\b(?:weekdays|working days|business days)\b", re.IGNORECASE)
_NO_ITEM = lazy(r"^(?:총액?|합계|총|소계|시작일?|종료일?|마감일?|예산|한도|total|sum|start|end|budget|deadline|discount|vat|tax|할인율?|부가세율?)$", re.IGNORECASE)


def dates(text: str, today: Optional[datetime.date] = None) -> str:
    """`text` with its dates written as 2027-01-04; one without a year is the next such day."""
    today = today or datetime.date.today()
    text = days.iso(text, today)

    def iso(m: "re.Match[str]") -> str:
        g = m.groupdict()
        try:
            y = int(g["y"]) if g.get("y") else today.year
            d = datetime.date(y, int(g["m"]), int(g["d"]))
            return (d if g.get("y") or d >= today else d.replace(year=y + 1)).isoformat()
        except ValueError:
            return m.group()

    text = re.sub(r"(?:(?P<y>\d{4})\s?[-./년]\s?)(?P<m>\d{1,2})\s?[-./월]\s?(?P<d>\d{1,2})(?:\s?일)?(?!\d)", iso, text)
    text = re.sub(r"(?<![\d-])(?P<m>\d{1,2})\s?월\s?(?P<d>\d{1,2})\s?일", iso, text)
    months = {m[:3]: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}

    def named(m: "re.Match[str]") -> str:
        year = m.group("y")
        try:
            d = datetime.date(int(year) if year else today.year, months[m.group("mon").lower()[:3]], int(m.group("d")))
            return (d if year or d >= today else d.replace(year=d.year + 1)).isoformat()
        except ValueError:
            return m.group()

    text = re.sub(r"\b(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.? (?P<d>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<y>\d{4}))?\b",
                  named, text, flags=re.IGNORECASE)
    for word, off in (("오늘", 0), ("내일", 1), ("모레", 2), ("today", 0), ("tomorrow", 1)):
        text = re.sub(rf"(?<![가-힣a-z]){word}(?=부터|\s*시작|$|\s|에)", (today + datetime.timedelta(off)).isoformat(), text, flags=re.IGNORECASE)
    return text


def _money(text: str) -> Any:
    m = re.search(arith.AMOUNT, text, re.IGNORECASE)
    return arith.amount(m.group())


_REFUND = lazy(r"환불|환급|캐시백|돌려받|\b(?:refund|cashback)\b", re.IGNORECASE)
_DATED = lazy(r"^(?:(?P<y>\d{4})\s?[-/.년]\s?)?(?P<m>\d{1,2})\s?[/월]\s?(?P<d>\d{1,2})(?:\s?일)?(?:에|:)?\s+(?P<rest>\D.*)$")


def refund(name: str) -> bool:
    return bool(_REFUND.search(name))


def past_day(y: Any, m: Any, d: Any, today: Optional[datetime.date] = None) -> Optional[datetime.date]:
    """A day money was spent on: without a year, the one nearest to today."""
    today = today or datetime.date.today()
    found = []
    for year in ([int(y)] if y else [today.year - 1, today.year, today.year + 1]):
        try:
            found.append(datetime.date(year, int(m), int(d)))
        except ValueError:
            continue
    return min(found, key=lambda x: abs((x - today).days)) if found else None


_DIGIT_NAME = lazy(r"^\s*[A-Za-z]{1,4}-?\d{1,4}(?=\s?[A-Za-z가-힣])(?!\s?(?:원|won))")   # "A4용지 10박스"


def item(part: str, kind: str, each: str = "") -> Optional[Item]:
    """One item of a list, or None: also for an amount too large to count with."""
    try:
        m = _DATED.match(part.strip()) if kind == SPENT else None
        day = past_day(*m.group("y", "m", "d")) if m else None
        if m and day is not None:
            got = item(m.group("rest"), kind, each)
            return got._replace(o=day.isoformat()) if got else None
        if kind in KINDS:
            got = listkinds.entry(part, kind, 0)
            return Item(_braced(got[0])[:30], **got[1]) if got else None
        got = _item(_DIGIT_NAME.sub(lambda m: m.group().translate(_NOT_DIGITS), part), kind, each)
        return got._replace(name=got.name.translate(_DIGITS), unclear=got.unclear.translate(_DIGITS)) if got else None
    except arith.ParseError:
        return None


def _item(part: str, kind: str, each: str) -> Optional[Item]:
    """The item one part of a list writes. `each` settles what an unclear one means: "each" or "all"."""
    part = part.strip(" \t.。!~-•·").strip()
    part = re.sub(r"^\d+[.)]\s+", "", part)
    if kind != PLAN and not re.search(r"\d", part):
        return None
    if kind == PLAN:
        q = quantity.tail(part) if not _STAGE.match(part) else None
        if q and q.sizes.get("time") and q.unit in ("week", "weeks", "주", "주일", "day", "days", "일"):
            part = part[:q.start] + quantity.written(q.number) + " " + q.unit
        m = _STAGE.match(part)
        return Item(_named(m), d=(float(m.group("d")) if "." in m.group("d") else int(m.group("d"))) * (7 if re.match(r"주|week", m.group("unit").lower()) else 1), unclear=m.group("unit")) if m and _ok(m) else None
    m = _KO_ITEM.match(part) or _EN_ITEM.match(part)
    if m and _ok(m):
        q, p = arith.amount(m.group("q")), _money(m.group("p"))
        said = " ".join(x for x in (m.group("e1"), m.group("e2")) if x).lower()
        whole = bool(re.search(_ALL_OF, said, re.IGNORECASE))
        one = bool(re.search(rf"씩|{_EACH}|\bx\b|\bof\b", said, re.IGNORECASE)) or bool(re.search(r"[x×*]\s*[₩$]?\d", part, re.IGNORECASE)) or "짜리" in part
        if whole or not one and each == "all":
            unit = p / q if q else 0
            return Item(_named(m), q=q, u=int(unit) if float(unit).is_integer() else round(unit, 4)) if q and same_value(round(round(unit, 4) * q), p) else Item(_named(m), a=p)
        if one or each == "each" or q == 1:
            return Item(_named(m), q=q, u=p)
        return Item(_named(m), q=q, u=p, unclear=part)
    m = _KO_PRICE_FIRST.match(part)
    if m and _ok(m):
        return Item(_named(m), q=arith.amount(m.group("q")), u=_money(m.group("p")))
    m = _AMOUNT.match(part)
    return Item(_named(m), a=_money(m.group("p"))) if m and _ok(m) else None


def _named(m: "re.Match[str]") -> str:
    return " ".join(_braced(m.group("name")).replace(",", " ").split())


def _ok(m: "re.Match[str]") -> bool:
    if re.search(r"[-−]\s*$", m.group("name")):  # "수량 -5개": a number below zero, not a name with a dash
        return False
    return bool(re.search(r"[^\W\d_]", m.group("name"))) and not _NO_ITEM.match(_named(m)) and len(_named(m)) <= 30


_ASKED_KO = lazy(r"^(?P<body>[^\n]*\d[^\n]*?)(?:에 ?대한|으로|로|의)?\s+(?P<head>견적서?|청구서|인보이스)(?:를|을)?\s*(?:좀\s*)?(?:내|뽑아?|작성해?|만들어|써|부탁해?|해)?\s*(?:줘요?|주세요|줄래요?|요)?\s*[.!]*$")
_ASKED_EN = lazy(r"^(?:please\s+)?(?:(?:make|give me|write|prepare|create|i need|draft)\s+)?(?:an?\s+)?(?P<head>quote|quotation|invoice|estimate)\s+(?:for\s+|of\s+)?(?P<body>\d[^\n]*)$", re.IGNORECASE)
# "의자 20개, 단가 15000원": the price belongs to the item before it
_PRICE_OF = lazy(r"(?<=[^\W\d_]),\s*(?=(?:단가|개당|대당|하나당|unit price|price)\b)", re.IGNORECASE)


_ASKS_FIRST = lazy(r"^\s*(?P<head>(?:견적서?|청구서|인보이스)(?:를|을)?\s*(?:좀\s*)?(?:부탁|내|뽑아|작성|만들어|써)?[가-힣 ]{0,8})[.!]\s+(?=\S)|^\s*(?P<bare>견적서?|청구서|인보이스)\s+(?=[가-힣a-z]+ ?\d)", re.IGNORECASE)
_TIMES = lazy(rf"(?<=\d)(\s?{_COUNT})\s?[x×*]\s?(?=[₩$]?\d)", re.IGNORECASE)
_IN_BRACKETS = lazy(rf"\(\s*({_EACH}\s*{_A})\s*\)", re.IGNORECASE)
_NEXT_ITEM = lazy(rf"(?<=\d)(\s?[천백]?만?\s?원?)\s+(?=[가-힣a-z][가-힣a-z ]{{0,14}}?\s?\d+\s?{_COUNT}\s?개당)", re.IGNORECASE)


def _spelled(text: str) -> str:
    """"의자4개x12만 책상2개x30만" and "모니터 2대 (대당 30만원)" the way items are written: "의자4개 개당 12만, 책상2개 개당 30만"."""
    if len(text) > 1000 or not re.search(r"견적|청구서|인보이스|quot|invoice", text, re.IGNORECASE):
        return text
    m = _ASKS_FIRST.match(text)
    if m:
        text = f"{(m.group('head') or m.group('bare')).strip()}: {text[m.end():]}"
    if _TIMES.search(text) and re.search("[가-힣]", text):
        text = _NEXT_ITEM.sub(r"\1, ", _TIMES.sub(r"\1 개당 ", text))
        text = re.sub(r"(?<=[가-힣])(?=\d+\s?개? ?개당)", " ", text)
    return _IN_BRACKETS.sub(r"\1", text)


def _body(text: str) -> Tuple[str, str]:
    text = _spelled(text)
    m = _COLON.match(text.strip()) or _LINE.match(text.strip())
    if m:
        return m.group("head").lower(), m.group("body")
    t = text.lower()
    m = _ASKED_KO.match(text.strip()) or _ASKED_EN.match(text.strip())
    if m:  # "모니터 5대 개당 30만원 견적 내줘", "Quote for 5 monitors at 300,000 won each"
        return m.group("head").lower(), m.group("body")
    return ("split" if re.search(r"냈|썼|\bpaid\b", t) and re.search(r"나눠|나누|정산|더치|\bsplit\b|\bsettle\b|\bevenly\b", t) else ""), text


_MAY_COMPARE = lazy(r"비교|compar|\bvs\b|better|should i|나아|낫|좋|괜찮|추천|골라|선택", re.IGNORECASE)


def compared(text: str) -> Any:
    """The table of options a message begins (goa.compare), or None."""
    return compare.read(text) if _MAY_COMPARE.search(text) else None


def read(text: str, known: Sequence[str] = (), each: str = "") -> Optional[Read]:
    """The list a message begins, or None when it begins none. `known` are the words a spec that owns the message has for
    its own inputs: "견적서: 수량 20개, 단가 15000원" is a quote of one item, which that spec makes."""
    if len(text) > 4000:
        return None
    said = spoken.first(text)
    if said is not None:
        return said
    head, body = _body(text)
    if not re.search(r"\d", text) and not (head and (KINDS[listkinds.ROSTER].head.search(head) or KINDS[listkinds.SHOPPING].head.search(head) and "," in body and ":" in text)):
        return None
    if re.search(r"일정|스케줄|\bschedule\b", head) and re.search(r"일주일|한 ?주|두 ?주|하루|이틀|사흘|나흘|닷새|열흘", body):
        for word, n in (("일주일", 7), ("한 ?주", 7), ("두 ?주", 14), ("하루", 1), ("이틀", 2), ("사흘", 3), ("나흘", 4), ("닷새", 5), ("열흘", 10)):
            body = re.sub(rf"(?<![가-힣])(?:{word})(?![가-힣])", f"{n // 7}주" if n % 7 == 0 else f"{n}일", body)
    got = _read_kind(head, body, known)
    if got is not None:
        return got
    table = compared(text)
    if table is not None:
        return Read(listkinds.COMPARE, [Item(x) for x in table.options], {}, [], listkinds.Card(table.options, table.criteria, table.values, table.units))
    kind = next((k for k, pat in _KINDS if pat.search(head)), "")
    if not kind or _OTHER_WORK.search(head):
        return None
    if kind in (SPENT, TABLE, QUOTE) and re.search(r"나눠 ?(?:줘|내)|더치|\bsplit\b", body.lower()):
        kind = SPLIT
    if kind == PLAN:
        body = dates(body)
    if kind == QUOTE:
        body = _PRICE_OF.sub(" ", body)
    items: List[Item] = []
    options: Dict[str, Any] = {}
    unread: List[str] = []
    money = re.search(r"\s*\(통화 ([A-Z]{3})\)\s*$", body) if kind == QUOTE else None   # put there by goa.unplaced
    if money:
        options["currency"], body = money.group(1), body[:money.start()]
    said = _ISO.search(dates(head)) if kind == PLAN and _START.search(head) else None
    if said:  # "오늘부터 일정 짜줘: ..."
        options["start"] = said.group()
    if kind == PLAN and _WEEKDAYS.search(text):
        options["basis"] = "weekdays"
    for part in _PART.split(body):
        part = (part or "").strip()
        if not part:
            continue
        low = part.lower()
        if kind == PLAN and _ISO.search(part) and _FINISH.search(low) and not _START.search(low):
            options["finish"] = _ISO.search(part).group()  # type: ignore[union-attr]
            continue
        if kind == PLAN and _ISO.search(part) and (_START.search(low) or _ISO.sub("", part).strip(" ,") == ""):
            options["start"] = _ISO.search(part).group()  # type: ignore[union-attr]
            left = re.sub(r"시작일?(?:은|는|:)?|착수일?|부터|(?:에|으로)?\s*시작(?:해|하는)?\S*|\bstart(?:s|ing)?(?: date)?\b|\bfrom\b|\bon\b", " ", _ISO.sub(" ", part), flags=re.IGNORECASE).strip()
            got = item(left, kind) if left else None
            if got:
                items.append(got)
            continue
        m = re.search(r"(?:할인율?|discount)\D{0,8}(\d+(?:\.\d+)?)\s?(?:%|퍼센트|percent)|(\d+(?:\.\d+)?)\s?(?:%|퍼센트|percent) ?(?:할인|discount|off)", low)
        if kind == QUOTE and m:
            options["discount"] = float(m.group(1) or m.group(2))
            continue
        m = re.fullmatch(rf"\W*(?:할인|에누리|discount)(?:은|는|액은?)?\s*(?:of )?(?P<a>{_A})\W*|\W*(?P<b>{_A})\s*(?:할인|에누리|off|discount)\W*", low)
        if kind == QUOTE and m:   # an amount of money off the whole quote
            options["less"] = _money(m.group("a") or m.group("b"))
            continue
        m = re.search(r"(?:부가세율?|세율|vat|tax)\D{0,6}(\d+(?:\.\d+)?)\s?(?:%|퍼센트|percent)", low)
        if kind == QUOTE and (m or re.search(r"(?:부가세|vat).{0,4}(?:없이|없음|제외|면제)|\bno vat\b|\bwithout vat\b", low)):
            options["vat"] = float(m.group(1)) if m else 0
            continue
        got = item(part, kind, each)
        if got:
            items.append(got)
        elif re.search(r"\d", part) and not _WEEKDAYS.fullmatch(part):
            unread.append(part)
    if any(x.o for x in items):  # "12/1 점심, 12/2 점심": two items, told apart by their day
        names = [x.name for x in items]
        items = [x._replace(name=f"{x.name}({int(x.o[5:7])}/{int(x.o[8:])})") if x.o and names.count(x.name) > 1 else x for x in items]
    items = [x._replace(a=-x.a) if kind == SPENT and x.a and refund(x.name) else x for x in items]
    owned = [x for x in items if any(x.name.lower() == k.lower() for k in known)]
    # one item with a name is a quote too ("견적서: 모니터 5대 30만원"); without one, the quote of a quantity and a price is made
    alone = kind == QUOTE and len(items) == 1 and not unread and (items[0].q is not None and items[0].u is not None or each == "all")
    alone = alone or kind == SPENT and len(items) == 1 and not unread and bool(re.search(r"목록|\blist\b", head))   # a list that has only begun
    if len(items) < 2 and not alone or owned and (kind == QUOTE or len(owned) == len(items)):
        return None
    if kind == PLAN and options.get("basis"):
        items = [x._replace(d=x.d / 7 * 5 if re.match(r"주|week", x.unclear.lower()) else x.d) for x in items]
    if kind == PLAN:
        items = [x._replace(d=int(x.d) if float(x.d).is_integer() else x.d, unclear="") for x in items]
    if kind in (QUOTE, PLAN) and any(x.unclear for x in items) and each:
        items = [x._replace(unclear="") for x in items]
    options = {k: int(v) if isinstance(v, float) and v.is_integer() else v for k, v in options.items()}
    return Read(kind, items, options, unread)


def _read_kind(head: str, body: str, known: Sequence[str]) -> Optional[Read]:
    """A list of one of the kinds of `listkinds`, or None."""
    kinds = [k for k, v in KINDS.items() if head and v.head.search(head)]
    if not kinds or re.search(r"[?？]|얼마|몇 ", body):
        return None
    return next((r for r in (_of_kind_read(k, head, body, known) for k in kinds[:3]) if r is not None), None)


_PART_OF_PAY = lazy(r"수당|기본급|상여|보너스|공제|세금|식대|연장|야근|시급|주휴|퇴직|월급|급여|연봉|근속|성과급|교통비|\b(?:pay|bonus|tax|overtime|allowance|hours?|hourly|deduction|base|gross|net|rate)\b", re.IGNORECASE)


_LEDGER_TITLE = lazy(r"^\W*(?:(?:우리 ?집|이번 ?달|이달|\d{1,2}월|내|my|our|monthly|household|home|family)\s?)*(?:가계부|household (?:budget|ledger)|budget)\W*$", re.IGNORECASE)   # "월급" is an item of it, and no payslip


def _of_kind_read(kind: str, head: str, body: str, known: Sequence[str]) -> Optional[Read]:
    compound = [q for q in quantity.find(body.lower()) if not q.single] if kind in (listkinds.AGENDA, listkinds.WORKOUT, listkinds.RECIPE) else []
    cuts = [m.span() for m in _PART.finditer(body) if not any(q.start < m.start() < q.end for q in compound)]
    starts = [0, *(end for _, end in cuts)]
    ends = [*(start for start, _ in cuts), len(body)]
    parts = [body[a:b].strip() for a, b in zip(starts, ends) if body[a:b].strip()]
    if kind == listkinds.CARD:
        card = listkinds.card(parts)
        return Read(kind, [Item(x) for x in card.vendors], {}, [], card) if card else None
    items: List[Item] = []
    unread: List[str] = []
    for part in parts:
        try:
            got = listkinds.entry(part, kind, len(items))
        except arith.ParseError:
            got = None
        if got and (kind in (listkinds.AGENDA, listkinds.GOAL) or not _NO_ITEM.match(got[0])) and all(x.name.lower() != got[0].lower() for x in items) and None not in got[1].values():
            items.append(Item(_braced(got[0])[:30], **got[1]))
        elif re.search(r"\d", part) or kind in (listkinds.RECIPE, listkinds.ROSTER):
            unread.append(part)
    if kind == listkinds.SIZES and items:  # grams cannot be compared with pieces
        unread += [x.name for x in items if x.y != items[0].y]
        items = [x for x in items if x.y == items[0].y]
    if kind in (listkinds.MEALS, listkinds.WORKOUT) and any(x.y != items[0].y for x in items) or kind == listkinds.SHOPPING and unread:
        return None  # minutes and kilometres make no sum; a list with prices is one of what was spent
    if len(items) < KINDS[kind].least or len(unread) >= len(items) or not (kind == listkinds.LEDGER and _LEDGER_TITLE.match(head)) and any(x.name.lower() == k.lower() for x in items for k in known):
        return None
    if kind == listkinds.PAY and any(x.a is None or x.a < 100000 or _PART_OF_PAY.search(x.name) for x in items):
        return None  # hours, a rate or an allowance: one payslip
    if kind == listkinds.LEDGER and not any(listkinds.income(x.name) for x in items):
        return None  # a list of what was spent
    return Read(kind, items, {}, unread, base=listkinds.serves(head) if kind == listkinds.RECIPE else None)


def claims_for(r: Read, name: str, req: str, lang: str) -> List[Claim]:
    """The claims that begin a list."""
    ko, out = i18n.template_lang(lang) == "ko", []
    titles = [x.name for x in r.items]
    out.append(Claim(name + ".items", CONSTRAINT, ", ".join(titles), req, label=items_name(lang), source_ref=f"{r.kind}:{' '.join(map(str, range(1, len(titles) + 1)))}"))
    for i, x in enumerate(r.items, 1):
        out += item_claims(x, name, i, req, lang, r.kind)
    if r.card is not None:
        out.append(Claim(name + ".crit", CONSTRAINT, ", ".join(r.card.criteria), req, label="평가 기준" if ko else "criteria"))
        for i, vendor in enumerate(r.card.vendors, 1):
            out += [Claim(f"{name}.v{i}x{j}", ASSUMPTION, v, req, label=f"{vendor} {of}") for j, (of, v) in enumerate(zip(r.card.criteria, r.card.values[i - 1]), 1)]
        if r.kind == listkinds.COMPARE:
            out = [c for c in out if c.value is not None]
            out.append(Claim(name + ".units", CONSTRAINT, ", ".join(r.card.weights), req, label="단위" if ko else "units"))
            return out
        word = KINDS[r.kind].words["w"]["ko" if ko else "en"]
        out += [Claim(f"{name}.w{j}", ASSUMPTION, w, req, label=f"{of} {word}") for j, (of, w) in enumerate(zip(r.card.criteria, r.card.weights), 1)]
    if r.kind == listkinds.RECIPE:
        out.append(Claim(name + ".base", CONSTRAINT, r.base or 1, req, label="기준 인분" if ko else "servings it is written for"))
        out.append(Claim(name + ".serves", ASSUMPTION, r.base or 1, req, label="인분" if ko else "servings", source_ref="" if r.base else "default"))
    if r.kind == listkinds.PAY:
        out.append(Claim(name + ".tax", ASSUMPTION, 3, req, label="소득세율(%)" if ko else "income tax rate (%)", source_ref="default"))
    if r.kind == QUOTE:
        for key, default, label in (("discount", 0, _t("discount", "할인율")), ("vat", 10, _t("VAT", "부가세율"))):
            out.append(Claim(f"{name}.{key}", ASSUMPTION, r.options.get(key, default), req, label=label["ko" if ko else "en"], source_ref="" if key in r.options else "default"))
        if "less" in r.options:
            out.append(Claim(name + ".less", CONSTRAINT, r.options["less"], req, label="금액 할인" if ko else "money discount"))
        if "currency" in r.options:
            out.append(Claim(name + ".currency", CONSTRAINT, r.options["currency"], req, label="통화" if ko else "currency"))
    if r.kind == SPLIT and "currency" in r.options:
        out.append(Claim(name + ".currency", CONSTRAINT, r.options["currency"], req, label="통화" if ko else "currency"))
    if r.kind == PLAN:
        if r.options.get("finish") and not r.options.get("start"):
            out.append(Claim(name + ".finish", CONSTRAINT, r.options["finish"], req, label="맞출 종료일" if ko else "finish by"))
        else:
            out.append(Claim(name + ".start", ASSUMPTION, r.options.get("start"), req, label="시작일" if ko else "start date"))
        out.append(Claim(name + ".basis", ASSUMPTION, _BASIS["ko" if ko else "en"][0 if r.options.get("basis") else 1], req, label="날짜 기준" if ko else "days counted"))
    return out


def item_claims(x: Item, name: str, i: int, req: str, lang: str, kind: str = TABLE) -> List[Claim]:
    word = "ko" if i18n.template_lang(lang) == "ko" else "en"
    unit = f"({x.y})" if x.y else ""
    return [Claim(f"{name}.{f}{i}", CONSTRAINT if f in "oy" else ASSUMPTION, v, req, CONFIRMED, [], f"{x.name} {field_word(kind, f)[word]}" + (unit if f in "aw" else ""))
            for f, v in (("q", x.q), ("u", x.u), ("a", x.a), ("d", x.d), ("g", x.g), ("w", x.w), ("p", x.p), ("o", x.o), ("y", x.y or None)) if v is not None]
