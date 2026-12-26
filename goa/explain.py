"""How a value was worked out, written with the names and then with the numbers: "합계 금액 = 공급가액 + 세액 =
300,000 + 30,000 = 330,000". Also the questions about a value that say how it was worked out instead of its name."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from . import i18n
from .patterns import lazy
from .ontology import State
from .skills import Skill
from .specskill import SpecSkill

# "계산식 보여줘", "공식이 뭐야?": asked for the formula itself
FORMULA = lazy(r"계산 ?식|산식|수식|공식|계산 ?(?:방법|과정)|어떻게 ?(?:구한|구했|구해|계산한|계산했|계산된|계산됐|산출)|\bformulas?\b|\bhow (?:do|did) you (?:get|calculate|work out)\b")
_SIGN = {"sum": " + ", "sub": " − ", "mul": " × ", "div": " ÷ ", "pow": " ^ ", "power": " ^ "}
_RANK = {"sum": 1, "sub": 1, "mul": 2, "div": 2, "pow": 3, "power": 3}
_CALL = {"max": ("최댓값", "max"), "min": ("최솟값", "min"), "round": ("반올림", "round"), "ceil": ("올림", "round up"), "floor": ("내림", "round down"),
         "abs": ("절댓값", "abs"), "sqrt": ("제곱근", "sqrt")}
_TEST = {"gte": " ≥ ", "lte": " ≤ ", "gt": " > ", "lt": " < ", "eq": " = ", "ne": " ≠ "}
MAX_SHOWN = 600


def write(e: Any, name: Callable[[str], str], ko: bool, rank: int = 0) -> str:
    """The expression `e` with `name(id)` for each value, or "" when it is a choice of words and no arithmetic."""
    if isinstance(e, bool):
        return ""
    if isinstance(e, (int, float)):
        return i18n.number(e)
    if isinstance(e, str):
        return e
    if isinstance(e, list):
        parts = [write(x, name, ko) for x in e]
        return ", ".join(parts) if all(parts) else ""
    if not isinstance(e, dict):
        return ""
    if "ref" in e:
        return name(e["ref"])
    if "lookup" in e:
        of, rows = write(e["lookup"], name, ko), [(k, write(v, name, ko)) for k, v in e["table"].items()]
        rows += [("그 밖" if ko else "any other", write(e["default"], name, ko))] if e.get("default") is not None else []
        if not of or not all(v for _, v in rows) or any(isinstance(v, dict) and "ref" not in v for v in e["table"].values()):
            return ""
        table = " / ".join(f"{k} {v}" for k, v in rows)
        return f"[{of}별로 정해진 값: {table}]" if ko else f"[set for each {of}: {table}]"
    if "filter" in e:
        return ""
    op = next(iter(e))
    arg = e[op]
    if op == "cash":   # rounded to whole won: the sum it rounds is what is shown
        return write(arg[0], name, ko, rank)
    if op == "count":
        of = write(arg, name, ko)
        return of and (f"[{of} 개수]" if ko else f"[number of {of}]")
    if op in _SIGN:
        if not isinstance(arg, list):
            of = write(arg, name, ko)
            return of and (f"[{of}의 합]" if ko else f"[the sum of {of}]")
        mine = _RANK[op]
        # what comes after − ÷ ^ keeps its brackets even at the same rank: a − (b − c)
        parts = [write(x, name, ko, mine + (i > 0 and op not in ("sum", "mul") or op in ("pow", "power") and i == 0)) for i, x in enumerate(arg)]
        if not all(parts):
            return ""
        text = _SIGN[op].join(parts)
        return f"({text})" if mine < rank else text
    if op in _TEST:
        parts = [write(x, name, ko, 1) for x in arg]
        return _TEST[op].join(parts) if all(parts) else ""
    if op == "if":
        test, then, other = (write(x, name, ko) for x in arg)
        if not (test and then and other):
            return ""
        return f"({test}이면 {then}, 아니면 {other})" if ko else f"({then} if {test}, otherwise {other})"
    if op in _CALL:
        of = write(arg, name, ko)
        return of and f"{_CALL[op][0 if ko else 1]}({of})"
    return ""


def _without(e: Any, gone: Callable[[str], bool]) -> Any:
    """`e` without what an input nobody gave would add, take off, or bound."""
    if isinstance(e, list):
        return [_without(x, gone) for x in e]
    if not isinstance(e, dict) or "ref" in e:
        return e
    op = next(iter(e))
    if op == "if" and isinstance(e[op], list) and isinstance(e[op][0], dict):   # {"if": [step given?, with steps, without]}
        said = e[op][0].get("ref")
        if said is not None:
            return _without(e[op][2 if gone(said) else 1], gone)
    if op in ("sum", "sub") and isinstance(e[op], list):
        left = [x for x in e[op] if not (isinstance(x, dict) and gone(x.get("ref", "")))]
        if left and len(left) < len(e[op]) and (op == "sum" or left[0] == e[op][0]):
            return _without({op: left}, gone) if len(left) > 1 else _without(left[0], gone)
    return {k: _without(v, gone) for k, v in e.items()} if op not in ("format", "lookup", "filter") else e


def rule(skill: Skill, state: State, cid: str, ko: bool) -> str:
    """"공급가액 + 세액 = 300,000 + 30,000 = 330,000" for one result of `skill`, "" when words cannot say it."""
    if not isinstance(skill, SpecSkill) or cid not in skill.work or state.get(cid) is None:
        return ""

    def named(x: str) -> str:
        c = state.get(x)
        return c.label if c is not None and c.label else skill.label(x)

    def held(x: str) -> str:
        c = state.get(x)
        v = c.value if c is not None else None
        return i18n.number(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else ", ".join(map(str, v)) if isinstance(v, list) else str(v if v is not None else 0)

    e = skill.work[cid]["value"]
    if isinstance(e, dict) and "ref" in e:
        return ""
    if isinstance(e, dict) and isinstance(e.get("sum"), list):   # an input nobody gave, and that has no default, is no part of it
        e = {"sum": [x for x in e["sum"] if not (isinstance(x, dict) and "ref" in x and state.get(x["ref"]) is None)]}
    e = _without(e, lambda x: state.get(x) is None and "default" not in getattr(skill, "_items", {}).get(x, {"default": 0}))
    words = write(e, named, ko)
    value = state.get(cid).value
    if not words or not isinstance(value, (int, float)):
        return ""
    if isinstance(e, dict) and "lookup" in e:
        named_rows = getattr(skill, "_items", {}).get(e["lookup"].get("ref", ""), {}).get("option_names", {}).get("ko" if ko else "en", {})
        for k, shown in named_rows.items():
            words = words.replace(f" {k} ", f" {shown} ")
        return f"{words} = {i18n.number(value)}"
    numbers = write(e, held, ko)
    out = [words] + ([numbers] if numbers and numbers != words else []) + [i18n.number(value)]
    text = " = ".join(out)
    return text if len(text) <= MAX_SHOWN else words[:MAX_SHOWN]


# "부가세율이 몇 퍼센트로 계산된 거야?" asks for the value; "부가세 빼고 얼마야?" for the net amount.
_WORKED = lazy(r"(몇 ?(?:퍼센트|프로|%|[가-힣]{1,3}?)|얼마|뭐|무엇)(?:으로|로)\s*(?:계산|적용|반영|처리)(?:된|한|했|됐|되어|돼|하)[가-힣 ]*(?=[?？.!\s]*$)")
_WORKED_EN = lazy(r"^\W*what (.+?) (?:did you use|was used|did you apply|was applied|is (?:used|applied))\W*$")
_NET = lazy(r"^\W*(?:(?:그럼|그러면|혹시)\s+)?(?:부가세|부가가치세|세금|vat)(?:를|을|는|은)?\s*(?:빼고|빼면|뺀|제외하고|제외하면|제외한|제외|별도로?|없이)\s*(?:금액|값|가격|합계)?(?:은|는|이|가)?\s*(?:얼마[가-힣]*|알려\s*(?:줘|주세요)|계산해\s*(?:줘|주세요)|보여\s*(?:줘|주세요))?\W*$"
                  r"|^\W*(?:(?:so|and|ok),? )?(?:how much|what)(?: is it| is that| would it be|['’]s it|['’]s that| is the total| does it come to)? (?:without|before|excluding|net of|minus) (?:the )?(?:vat|tax)\W*$", re.IGNORECASE)
_GROSS = lazy(r"^\W*(?:(?:그럼|그러면|혹시)\s+)?(?:부가세|부가가치세|vat)(?:를|을|는|은|까지)?\s*(?:포함(?:하면|해서|하고|한)?|더하면|합치면|넣으면)\s*(?:금액|값|가격|합계)?(?:은|는|이|가)?\s*(?:얼마[가-힣]*|알려\s*(?:줘|주세요))\W*$"
                    r"|^\W*(?:(?:so|and|ok),? )?(?:how much|what)(?: is it| is that| would it be|['’]s it|['’]s that| is the total| does it come to)? (?:with|including|after) (?:the )?(?:vat|tax)\W*$", re.IGNORECASE)


def plainly(text: str, skills: List[Skill]) -> str:
    """`text` as the plain question for the value it is about, or as it was."""
    t = text.strip()
    for pat, ends in ((_NET, (".net",)), (_GROSS, (".total",))):
        if pat.match(t):
            for s in skills:
                ids: Dict[str, str] = {end: cid for cid in s.produces for end in (*ends, ".tax") if cid.endswith(end)}
                if len(ids) == 2:
                    label = s.label(ids[ends[0]])
                    return f"{i18n.josa(label, '이/가')} 얼마야?" if s.lang == "ko" else f"What is the {label}?"
    m = _WORKED_EN.match(t.lower())
    if m:
        return f"What is the {m.group(1)}?"
    return _WORKED.sub("얼마야", t)


def beside(skill: Skill, cid: str, state: State, ko: bool) -> str:
    """What VAT makes of a net amount, and what is in a total: said with either, so that neither is taken for the other."""
    stem, _, end = cid.rpartition(".")
    net, tax, total = (state.get(f"{stem}.{x}") for x in ("net", "tax", "total"))
    if end not in ("net", "total") or not all(c is not None and isinstance(c.value, (int, float)) and skill.names(c.id) for c in (net, tax, total)):
        return ""
    a, b, c = (i18n.number(x.value) for x in (net, tax, total))
    if end == "net":
        return f" 부가세 {i18n.josa(b, '을/를')} 더하면 {c}입니다." if ko else f" With {b} VAT it is {c}."
    return f" 공급가액 {a}, 부가세 {b}입니다." if ko else f" That is {a} plus {b} VAT."


def asked(t: str) -> Optional["re.Match[str]"]:
    return FORMULA.search(t)


__all__ = ["FORMULA", "asked", "beside", "plainly", "rule", "write"]
