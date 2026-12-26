"""A few words after finished work, written out in full: "의자를 6개로", "의자 6개", "책상은 빼고", "예산 40만원", "1억", "달성률은?".

`full` gives the sentence the other readers know ("의자를 6개로 바꿔줘"), and only when the words name a value or an item of
the work there is, or one single value can take them. Everything else comes back as it was sent."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from . import arith, log, notes, numerals, settled
from .intake import Message, whole
from .lists import ListSkill
from .patterns import lazy
from .skills import TripSkill
from .specskill import DEFAULT, SpecSkill

if TYPE_CHECKING:
    from .agent import Agent

_log = log.get("shortly")
MAX_CHARS = 60
_LEAD = lazy(r"^\W*(?:(?:근데|그런데|음+|그럼|그러면|아|어|참|저기|혹시|그리고|아니|ok|okay|hmm+|well|oh|so|then)[\s,.~]+)+", re.IGNORECASE)
_JUST = lazy(r"^\W*(?:방금|아까|마지막)\s?(?:적은\s?|말한\s?|넣은\s?|쓴\s?)?(?:거|것|건|돈)?(?:은|는|을|를)?\s*(?:취소|빼|지워|삭제|없던\s?걸로)[가-힣 ]*\W*$|^\W*(?:remove|cancel|take back|delete) (?:that|the last (?:one|entry))\W*$")
_VALUE = lazy(rf"^(?P<name>[^\d,:：?？]{{1,30}}?)(?P<josa>을|를|은|는|만)?\s*(?P<v>[₩$]?(?:{arith.AMOUNT})\s?(?P<unit>[가-힣%]{{0,3}}?))(?P<to>으로|로)?(?:요)?\s*[.!~]*$", re.IGNORECASE)
_VALUE_EN = lazy(rf"^(?:the )?(?P<name>[a-z][a-z ]{{0,29}}?)(?: to| at|:)? (?P<v>[₩$]?(?:{arith.AMOUNT})(?: ?(?:won|units?|pcs|%))?)\W*$", re.IGNORECASE)
_OUT = lazy(r"^(?P<name>[^\d,?？]{1,30}?)(?:은|는|을|를|만)?\s*(?:빼고|제외하고|없이)(?:요)?\s*[.!~]*$|^(?:without|minus|no) (?:the )?(?P<en>[a-z][a-z ]{0,29}?)\W*$", re.IGNORECASE)
_ALONE = lazy(rf"^(?P<v>[₩$]?(?:{arith.AMOUNT})\s?(?P<unit>[가-힣%]{{0,3}}?|won|years?|months?))(?:으로|로)?(?:\s?(?:해 ?줘|해 ?주세요|이야|야|요|이요|입니다))?\s*[.!~]*$", re.IGNORECASE)
_RESULT = lazy(r"^(?P<name>[가-힣][가-힣 ]{0,14}?)(?P<rest>(?:은|는|이|가)?\s*(?:얼마[가-힣]*|몇[가-힣% ]*|알려 ?줘)?\s*[?？]*)$")
_NOW = lazy(r"^(?P<name>[가-힣]{1,10})(?P<rest>(?:을|를|은|는)?\s*\d.*(?:바꿔|변경|수정|고쳐|해)\s?(?:줘|주세요)\W*)$")

_WHOLE = ("합계", "총액", "총합", "합산")


def full(a: "Agent", text: str) -> str:
    """`text` written out, or as it is."""
    if len(text) > MAX_CHARS or "\n" in text:
        return text
    jobs, said = a._jobs(), notes.last(a)
    if said.get("Keeps") and _JUST.match(text.strip().lower()):
        return Message("undo that" if text.isascii() else "방금 바꾼 거 취소해줘", whole(text), getattr(text, "redacted", False))
    if not jobs:
        return text
    if any(said.get(k) for k in ("Waits", "Unclear", "Which", "Clarify")):
        return text   # a question waits for these words
    t = _LEAD.sub("", text.strip()) or text
    plain = numerals.plain(t).strip()
    got = _full(plain, jobs) or (t if t != text.strip() and not a.open_tasks() and any(settled._at(x.lower(), plain.lower()) for j in jobs for i in getattr(j.skill, "inputs", ()) for x in [*j.skill.names(i["id"]), *j.skill.called(i["id"])]) else "")
    if not got or got == text:
        return text
    _log.info("%r is read as %r", str(text), got)
    return Message(got, whole(text), getattr(text, "redacted", False))


def _item(name: str, jobs: List[Any]) -> str:
    """The item `name` is, when one list alone has it."""
    hits = [x for j in jobs if isinstance(j.skill, ListSkill) for _, x in j.skill.items if x.lower() == name.lower().strip() or x.lower() == name.lower().strip() + "s"]
    return hits[0] if len(hits) == 1 else ""


def _full(t: str, jobs: List[Any]) -> str:
    m = _VALUE.match(t)
    if m:
        name, money = m.group("name").strip(), bool(re.search(r"[₩$원천만억]", m.group("v")))
        if name in ("예산", "총예산") and money and any(isinstance(j.skill, TripSkill) for j in jobs) and len([j for j in jobs if _names(j, name)]) < 1:
            return f"예산을 {m.group('v')}으로 바꿔줘"
        if _item(name, jobs) and (m.group("to") or not money):
            return f"{name}{m.group('josa') if m.group('josa') in ('을', '를') else ''} {m.group('v')}{m.group('to') or '로'} 바꿔줘"
    m = _VALUE_EN.match(t)
    if m and _item(m.group("name"), jobs) and not re.search(r"won|[₩$]", m.group("v")):
        return f"change {m.group('name')} to {m.group('v')}"
    m = _OUT.match(t)
    if m and _item(m.group("name") or m.group("en"), jobs):
        return f"{m.group('name')} 빼줘" if m.group("name") else f"remove {m.group('en')}"
    m = _ALONE.match(t)
    if m:
        got = _only_place(m.group("v"), jobs)
        return f"{got} {m.group('v')}으로 바꿔줘" if got else ""
    m = _RESULT.match(t) or _NOW.match(t)
    label = _ending(m.group("name"), jobs) if m else ""
    return f"{label}{m.group('rest')}" if m and label else ""


def _names(job: Any, name: str) -> bool:
    return any(name == x for i in getattr(job.skill, "inputs", ()) for x in job.skill.names(i["id"]))


def _only_place(said: str, jobs: List[Any]) -> str:
    """The label of the one value nobody has given yet, of the last work, that can be `said`; "" when several can."""
    main = [j for j in jobs if isinstance(j.skill, SpecSkill) and not isinstance(j.skill, ListSkill)]
    if not main or len(jobs) > 1:
        return ""
    job, x = main[0], arith.amount(re.search(arith.AMOUNT, said, re.IGNORECASE).group())  # type: ignore[union-attr]
    unit = re.sub(r"[\d.,\s₩$천만억]|천만|백만", "", said).lower()
    fits: List[Tuple[str, str]] = []
    for i in job.skill.inputs:
        c = job.state.get(i["id"])
        if i["parse"] != "number" or c is None or c.source_ref != DEFAULT or job.skill._outside(i["id"], x):
            continue
        own = str(i.get("unit") or "")
        words = {own, *map(str, i.get("units", ())), *map(str, i.get("keywords", ()))} - {""}
        if unit in ("", "원", "won") and own or unit not in ("", "원", "won") and unit not in words:
            continue
        # a round sum of ten thousand or more is money, not a count of years
        if x >= 10000 and i.get("default") is not None and i["default"] < 1000 or x < 1000 and (i.get("default") or 0) >= 100000:
            continue
        fits.append((i["id"], job.skill.label(i["id"])))
    return fits[0][1] if len(fits) == 1 else ""


def _ending(name: str, jobs: List[Any]) -> str:
    """The full name of the one value whose last word is `name`: "신규 가입 달성률" for "달성률"."""
    hits = {c.label for j in jobs if isinstance(j.skill, ListSkill) for c in j.state if "#" not in c.id and c.id.startswith(j.skill.name + ".") and (c.label.endswith(" " + name) or name in _WHOLE and c.label in _WHOLE)}
    if any(c.label == name for j in jobs for c in j.state):
        return ""
    return hits.pop() if len(hits) == 1 else ""


__all__ = ["full"]
