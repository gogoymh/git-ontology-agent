"""What a model settled, read as work of its own: questions about it, and corrections of what it computed by a formula, are
answered from the state, by the labels the claims have."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import arith, log, worked
from .admit import RESERVED
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, Claim, State, _readable_alias
from .skills import Skill
from .specskill import CalcError, Called, SpecError, SpecSkill, _Num, _is_number, _num, _show

_log = log.get("modelled")

NAME = "modelled"


def _percent(v: Any) -> bool:
    return str(v).strip().endswith(("%", "퍼센트", "percent"))


class ModelledSkill(SpecSkill):
    """The labelled claims of a state as one spec: numbers the user gave are inputs, formulas are the work."""

    def __init__(self, claims: Sequence[Claim], lang: str):
        self.held: Dict[str, Claim] = {c.id: c for c in claims}
        count: Dict[str, int] = {}
        for c in claims:
            count[c.label.lower().strip()] = count.get(c.label.lower().strip(), 0) + 1
        made = {c.id for c in claims if c.formula}
        inputs = [{"id": c.id, "type": c.type, "label": c.label, "parse": "number", "keywords": [c.label.lower()], **({"unit": "%"} if _percent(c.value) else {})}
                  for c in claims if c.type in (CONSTRAINT, ASSUMPTION) and not c.formula and c.label.strip() and count[c.label.lower().strip()] == 1
                  and worked.number(c.value) is not None]
        there = {i["id"] for i in inputs} | made
        work = [{"id": c.id, "type": c.type, "label": c.label or c.id, "depends_on": [d for d in worked.names(c.formula) if d in there],
                 "value": arith.parse(c.formula, lambda name: {"ref": name})} for c in claims if c.formula]
        super().__init__({"name": NAME, "title": {"en": "the results so far", "ko": "지금까지 정리한 내용"}, "triggers": ["지금까지 정리한 내용", "the results so far"],
                          "inputs": inputs, "claims": work}, lang, NAME)
        self.produces = tuple([c.id for c in claims if c.type in (FINDING, DECISION) and not c.formula] + self.order)

    def _number_words(self, item: Dict[str, Any]) -> List[str]:
        return [Called(w) for w in super()._number_words(item)]

    def names(self, cid: str) -> List[str]:
        c = self.held.get(cid)
        return [c.label] if c is not None and c.label else []

    def called(self, cid: str) -> List[str]:
        return []

    def label(self, cid: str) -> str:
        c = self.held.get(cid)
        return c.label or cid if c is not None else cid

    def _in_unit(self, cid: str, num: _Num, t: str) -> Tuple[_Num, str]:
        return num, ""

    def _load(self, cid: str, value: Any) -> Any:
        """The number a value holds as the user reads it: 20 of "20명", 10 of "10%"."""
        if isinstance(value, list):
            return _num([self._load(cid, x) for x in value])
        n = worked.number(value)
        return value if n is None else arith.tidy(n * 100 if _percent(value) else n)

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        out = super().interpret(text, req, state, at)
        for c in out:
            old = state.get(c.id)
            if old is not None and _is_number(c.value):
                c.value = f"{_show(c.value)}%" if _percent(old.value) else worked.styled(c.value, old.value)
                c.evidence = old.evidence
        return out

    def _next(self, state: State) -> Tuple[Optional[str], Any, List[str]]:
        why = []
        for cid in self._todo(state):
            c = state.get(cid) or self.held[cid]
            if any(state.get(d) is not None and state.get(d).status != CONFIRMED for d in self.work[cid]["depends_on"]):
                continue
            try:
                return cid, worked.styled(worked.compute(c.formula, state), c.value), []
            except (worked.Unworked, CalcError) as e:
                _log.info("%s cannot be computed: %s", cid, e)
                zero = "zero" in str(e)
                why.append((f"{self.label(cid)} 값을 계산할 수 없습니다. " + ("0으로 나누게 됩니다." if zero else "결과가 너무 크거나 수가 아닙니다.")) if self.lang == "ko" else
                           f"The {self.label(cid)} cannot be computed: " + ("it divides by zero." if zero else "the result is not a usable number."))
        return None, None, why

    def next_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        cid, value, _ = self._next(state)
        if cid is None:
            return None
        c = state.get(cid) or self.held[cid]
        _log.info("%s worked out: %s", cid, value)
        return [Claim(cid, c.type, value, req, CONFIRMED, list(c.depends_on), c.label, at, evidence=c.evidence, formula=c.formula)]


def skill_on(state: State, skills: Sequence[Skill], lang: str) -> Optional[ModelledSkill]:
    """The skill over what a model settled on `state`, None when it settled nothing."""
    claims = [c for c in state if c.type in (CONSTRAINT, ASSUMPTION, FINDING, DECISION) and c.status == CONFIRMED and c.value is not None
              and not c.id.startswith(RESERVED) and not any(x in c.id for x in "#@")
              and not c.id.endswith((".link", ".rule")) and not _readable_alias(c.id)
              and not any(s.names(c.id) for s in skills if isinstance(s, SpecSkill))]
    if not any(c.type in (FINDING, DECISION) for c in claims):
        return None
    try:
        return ModelledSkill(claims, lang)
    except (SpecError, worked.Unworked, arith.ParseError) as e:
        _log.warning("what the model settled cannot be read as work: %s", e)
        return None


__all__ = ["ModelledSkill", "NAME", "skill_on"]
