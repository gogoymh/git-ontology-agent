"""Work as a table, as CSV, over a range of one input, and by what moves a result most. Everything is computed in memory.

    table     "지금 값을 표로 정리해줘"                         every value there is
    json      "JSON으로 내보내줘"                              the same, for a program
    csv       "CSV로 뽑아줘"                                  the same, to paste into a spreadsheet
    sweep     "수량 10부터 50까지 10씩 바꿔 가며 합계 표로"      a result for each value of one input
    impact    "합계에 가장 영향이 큰 조건이 뭐야?"               each numeric input 10% higher, one at a time
    derived   "합계의 10%는?"                                 a sum over a value the work holds"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, List, Optional, Sequence, Tuple

from . import calculator, i18n, inquiry, log, settled
from .inquiry import Job, Reply, _finish, _number, _spoken, _suppose, _Words
from .ontology import CONFIRMED, PROGRESS, REQUEST, Claim, State
from .skills import Skill
from .specskill import SpecSkill, _tokens

_log = log.get("tables")

MAX_ROWS = 30          # rows of one sweep
MAX_COLUMNS = 4        # results of one sweep
IMPACT = 10            # percent each input is raised by

_TABLE = re.compile(r"표로|표를|표 ?(?:하나|좀|만들|그려|보여)|도표|\btable\b")
_CSV = re.compile(r"(?<![a-z])csv(?![a-z])|씨에스브이|(?:엑셀|스프레드시트)(?:에|로|용)|\b(?:for|in|into) (?:excel|a spreadsheet)\b", re.IGNORECASE)
_JSON = re.compile(r"(?<![a-z])json(?![a-z])|제이슨", re.IGNORECASE)
# "수량 10, 20, 30일 때": the values to try, one by one.
_ONE = r"\d+(?:,\d{3})*(?:\.\d+)?\s?(?:천만|백만|십만|만|천|억|k\b|m\b)?"
_LISTED = re.compile(rf"{_ONE}[가-힣%]{{0,2}}(?:(?:,\s*and\s+|,\s+|\s*(?:와|과|랑|하고|and)\s+|\s*/\s*){_ONE}[가-힣%]{{0,2}})+")
_RANGE_KO = re.compile(r"부터|에서")
_IMPACT = re.compile(r"영향(?:이|을|력|도)?.{0,12}(?:크|큰|많|미치|주는|순|큰지|뭐|무엇)|(?:민감도|기여도)|가장.{0,10}(?:영향|좌우|크게 ?(?:바꾸|바뀌|움직))|(?:좌우하는|크게 ?바꾸는)"
                     r"|\b(?:biggest|most|largest|greatest|strongest) (?:impact|effect|influence)\b|\bsensitivity\b|\b(?:affects?|moves?|influences?|drives?|matters?)\b.*\bmost\b|\bmost sensitive\b")
_OTHER = re.compile(r"비교|\bcompar")


def answer(text: str, jobs: Sequence[Job], skills: Sequence[Skill], lang: str) -> Optional[Reply]:
    """The answer to a question for a table, a ranking or a sum over a held value; None when `text` is none of them."""
    t = text.lower()
    if not jobs:
        return None
    table, csv = bool(_TABLE.search(t)), bool(_CSV.search(t))
    as_json = bool(_JSON.search(t)) and not settled.CHANGE.search(t)
    impact = bool(_IMPACT.search(t)) and (inquiry._asks(t) or not settled.CHANGE.search(t))
    about = [j for j in jobs if j.skill.name in {s.name for s in settled.owners(skills, text)}]
    if not about:
        said = [(j, len(_spoken(t, j.skill, _finish(j.skill, j.state.copy())))) for j in jobs]
        best = max(n for _, n in said)
        about = [j for j, n in said if n == best] if best else list(jobs)
    elif _names_new_work(t, about):
        return None
    say = _Words(lang)
    if as_json:
        got = _json(about, say)
        return Reply("json", got, about[0].ref) if got else None
    if table or csv:
        for job in about:
            got = _sweep(t, job, say, csv)
            if got:
                return Reply("table", got, job.ref)
        if re.search(r"부터.*까지|\bfrom\b.*\bto\b", t) or _OTHER.search(t):
            return None
        parts = [_values(j, say, csv, len(about) > 1) for j in about]
        parts = [p for p in parts if p]
        return Reply("csv" if csv else "table", "\n\n".join(parts), about[0].ref) if parts else None
    if impact:
        rows = [(j, r) for j, r in ((j, _impact(t, j, say)) for j in about) if r]
        if rows:
            return Reply("impact", rows[0][1] if len(rows) == 1 else "\n".join(r for _, r in rows), rows[0][0].ref)
    return None


def _names_new_work(t: str, about: Sequence[Job]) -> bool:
    return any(settled.another(t, j.skill) for j in about)


def _values_of(job: Job) -> Tuple[State, List[Claim]]:
    state = _finish(job.skill, job.state.copy())
    rows = [c for c in state if c.type not in (REQUEST, PROGRESS) and "#" not in c.id and c.status == CONFIRMED
            and job.skill.names(c.id) and c.value is not None and not (c.id.startswith("own.") and job.skill.name != "own")]
    made = {cid: i for i, cid in enumerate(job.skill.produces)}
    asked = {i["id"]: k for k, i in enumerate(getattr(job.skill, "inputs", ()))}
    rows.sort(key=lambda c: (c.id in made, made.get(c.id, asked.get(c.id, 0))))
    return state, rows


def _exact(v: Any) -> str:
    return format(v, ",") if _number(v) else ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)


def _md(cells: Sequence[str]) -> str:
    return "| " + " | ".join(" ".join(c.replace("|", "\\|").split()) for c in cells) + " |"


def _grid(head: Sequence[str], rows: Sequence[Sequence[str]], numeric: Sequence[bool]) -> str:
    return "\n".join([_md(head), "|" + "|".join("---:" if n else "---" for n in numeric) + "|", *map(_md, rows)])


def cell(v: Any) -> str:
    """One CSV cell. Text a spreadsheet would run as a formula (= + - @, a tab or a line break first) gets a quote before
    it; numbers stay numbers."""
    if _number(v):
        return format(Decimal(repr(v)), "f") if isinstance(v, float) and "e" in repr(v) else str(v)
    s = ", ".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)
    if re.match(r"\s*[=+\-@＝＋－＠\t\r\n]", s):
        s = "'" + s
    return '"' + s.replace('"', '""') + '"' if re.search(r'[",\n\r;]|^\s|\s$', s) else s


def _csv(rows: Sequence[Sequence[Any]]) -> str:
    return "```csv\n" + "\n".join(",".join(cell(v) for v in r) for r in rows).replace("```", "'''") + "\n```"


def _source(c: Claim, skill: Skill, say: _Words) -> str:
    return say("계산", "computed") if c.id in skill.produces else inquiry._source(c, skill, say)


def _values(job: Job, say: _Words, csv: bool, titled: bool) -> str:
    state, rows = _values_of(job)
    if not rows:
        return ""
    skill = job.skill
    head = say(("항목", "값", "출처"), ("Item", "Value", "From"))
    shown = [(c.label or c.id, skill.shown(c.id, c.value) if isinstance(skill, SpecSkill) else c.value, _source(c, skill, say)) for c in rows]
    title = skill.title_on("", state)
    lead = say(f"{title}의 지금 값입니다.", f"{title}, as it is now.") + (" " + say.unfinished(job) if say.unfinished(job) else "")
    if csv:
        return lead + "\n" + _csv([head, *shown])
    return lead + "\n" + _grid(head, [(a, _exact(v), s) for a, v, s in shown], (False, True, False))


def _json(jobs: Sequence[Job], say: _Words) -> str:
    """The values of `jobs` as one JSON document: a list when there is more than one piece of work."""
    out, titles = [], []
    for job in jobs:
        state, rows = _values_of(job)
        if not rows:
            continue
        title = job.skill.title_on("", state)
        titles.append(title + (" " + say.unfinished(job) if say.unfinished(job) else ""))
        out.append({"work": title, "values": [{"name": c.label or c.id, "value": job.skill.shown(c.id, c.value) if isinstance(job.skill, SpecSkill) else c.value,
                                               "from": _source(c, job.skill, say)} for c in rows]})
    if not out:
        return ""
    # a fence inside a value would end the block early; \\u0060 is the same character to every reader
    body = json.dumps(out[0] if len(out) == 1 else out, ensure_ascii=False, indent=2, allow_nan=False).replace("`", "\\u0060")
    return say(f"{', '.join(titles)}의 지금 값입니다.", f"{', '.join(titles)}, as it is now.") + "\n```json\n" + body + "\n```"


def _sweep(t: str, job: Job, say: _Words, csv: bool) -> Optional[str]:
    """Results for every value of one input over a range."""
    skill = job.skill
    if not isinstance(skill, SpecSkill):
        return None
    m = (re.search(r"(?P<a>\d[\d,.]*\s?(?:천만|백만|십만|만|천|억)?)[^\d,.]{0,8}?(?:부터|에서)\s*(?P<b>\d[\d,.]*\s?(?:천만|백만|십만|만|천|억)?)[^\d]{0,8}?(?:까지|사이)", t)
         or re.search(r"(?:from|between)\s+[₩$]?(?P<a>\d[\d,.]*\s?(?:k|m)?)\b[^\d]{0,12}?(?:to|and|through)\s+[₩$]?(?P<b>\d[\d,.]*\s?(?:k|m)?)", t))
    named = None if m else _LISTED.search(t)
    if named:
        m = named
    if not m:
        return None
    listed = [_amount(x) for x in re.findall(_ONE, m.group())] if named else []
    ends = [_amount(m.group(g)) for g in ("a", "b")] if not named else [listed[0], listed[-1]]
    step = re.search(r"(?P<s>\d[\d,.]*\s?(?:천만|백만|십만|만|천|억)?)[^\d\s]{0,3}\s?(?:씩|단위|간격)", t[m.end():]) \
        or re.search(r"(?:by|steps? of|every|increments? of)\s+[₩$]?(?P<s>\d[\d,.]*\s?(?:k|m)?)", t[m.end():])
    if None in ends or None in listed:
        return None
    start, stop = ends
    base = _finish(skill, job.state.copy())
    left = t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]
    said = _spoken(left, skill, base)
    inputs = [s.cid for s in said if s.cid in skill._items and skill._items[s.cid]["parse"] == "number"]
    before = [s.cid for s in said if s.cid in inputs and s.start < m.start()]
    if not inputs:  # named only by what is counted: "10명부터 50명까지"
        inputs = [cid for cid, words in skill._num_keywords if any(re.search(re.escape(w) + r"(?:부터|에서|까지)|\b" + re.escape(w) + r"\b", m.group() + " " + t[m.end():m.end() + 12]) for w in words)]
    if not inputs:
        names = ", ".join(skill.label(i["id"]) for i in skill.inputs if i["parse"] == "number")
        return say(f"어느 조건을 바꿔 볼지 알려 주세요: {names}.", f"Tell me which value to change: {names}.")
    cid = (before or inputs)[-1 if before else 0]
    item, label = skill._items[cid], skill.label(cid)
    by = _amount(step.group("s")) if step else None
    if by is None and not named:
        by = _round_step(abs(stop - start))
    if not by and not named:
        return say("간격은 0보다 커야 합니다. 예: ‘10씩’.", "The step has to be more than 0, like “in steps of 10”.")
    way = 1 if stop >= start else -1
    many = len(listed) or int(abs(stop - start) / by) + 1
    values = listed[:MAX_ROWS] or [start + way * by * k for k in range(min(many, MAX_ROWS))]
    values = [int(v) if v == v.to_integral_value() else float(v) for v in values]
    refused = [v for v in values if skill._outside(cid, v)]
    values = [v for v in values if v not in refused]
    results = [s.cid for s in said if s.cid in skill.produces and _number(base.get(s.cid).value)]
    results = list(dict.fromkeys(results))
    trials = [_suppose(skill, base, [Claim(cid, item["type"], v, "probe", label=label)]) for v in values]
    if not results:
        moved = [c for c in skill.produces if _number(base.get(c).value if base.get(c) is not None else None) and c in base.dependents([cid])]
        decided = [c for c in moved if skill.work[c]["type"] == "Decision"] or moved
        results = decided[-MAX_COLUMNS:]
    results = results[:MAX_COLUMNS]
    if not results:
        return say(f"{i18n.josa(label, '을/를')} 바꿔도 달라지는 숫자가 없습니다.", f"No number changes with the {label}.")
    rows: List[List[Any]] = []
    for v, trial in zip(values, trials):
        got = [trial.get(r) for r in results]
        rows.append([v, *(c.value if c is not None and c.status == CONFIRMED else say("계산 불가", "no value") for c in got)])
    head = [label, *(skill.label(r) for r in results)]
    out = [say(f"{i18n.josa(label, '을/를')} 바꿔 가며 계산한 결과입니다.", f"The results as the {label} changes.")]
    out.append(_csv([head, *rows]) if csv else _grid(head, [[_exact(v) for v in r] for r in rows], [True] * len(head)))
    if many > MAX_ROWS:
        out.append(say(f"{many:,}줄 가운데 앞 {MAX_ROWS}줄만 계산했습니다. 간격을 넓히면 끝까지 볼 수 있습니다.",
                       f"That would be {many:,} rows, so I stopped after {MAX_ROWS}. A wider step shows the whole range."))
    if refused:
        out.append(say(f"{label} {len(refused)}개 값은 받을 수 없어 뺐습니다.", f"I left out {len(refused)} values the {label} cannot take."))
    out.append(say("저장된 값은 그대로입니다.", "Nothing stored was changed."))
    return "\n".join(out)


def _amount(text: str) -> Optional[Decimal]:
    nums = [n for n in _tokens(text.strip().rstrip(".,")) if n.value is not None]
    return Decimal(repr(nums[0].value)) if len(nums) == 1 and abs(nums[0].value) < 1e16 else None


def _round_step(width: Decimal) -> Decimal:
    """A step of 1, 2 or 5 times a power of ten that makes at most eleven rows."""
    if width <= 10:
        return Decimal(1)
    size = Decimal(10) ** (len(str(int(width))) - 2)
    return next(size * k for k in (1, 2, 5, 10, 20) if width / (size * k) <= 10)


def _impact(t: str, job: Job, say: _Words) -> Optional[str]:
    """Which input moves a result most when each is raised by the same part of itself."""
    skill = job.skill
    if not isinstance(skill, SpecSkill):
        return None
    base = _finish(skill, job.state.copy())
    said = [s.cid for s in _spoken(t, skill, base) if s.cid in skill.produces and _number(base.get(s.cid).value)]
    ends = [c for c in skill.produces if base.get(c) is not None and _number(base.get(c).value)]
    decided = [c for c in ends if skill.work[c]["type"] == "Decision"]
    out = said[0] if said else (decided or ends or [""])[-1]
    if not out:
        return None
    name, now = base.get(out).label or out, base.get(out).value
    rows: List[Tuple[float, str, Any]] = []
    fixed: List[str] = []
    for item in skill.inputs:
        c = base.get(item["id"])
        if item["parse"] != "number" or c is None or not _number(c.value):
            continue
        label = c.label or c.id
        if not c.value or out not in base.dependents([c.id]):
            fixed.append(label + (say("(지금 0)", " (0 now)") if not c.value else ""))
            continue
        up = Decimal(repr(c.value)) * (100 + IMPACT) / 100
        trial = _suppose(skill, base, [Claim(c.id, item["type"], int(up) if up == up.to_integral_value() else float(up), "probe", label=label)])
        got = trial.get(out)
        if got is None or got.status != CONFIRMED or not _number(got.value):
            fixed.append(label)
            continue
        rows.append(((got.value - now) / abs(now) * 100 if now else float(got.value - now), label, got.value))
    if not rows:
        return None
    rows.sort(key=lambda r: -abs(r[0]))
    unit = "%" if now else ""
    body = "\n".join(f"{i}. {label}: {name} {i18n.number(now)} → {i18n.number(v)} ({'+' if d >= 0 else '−'}{i18n.number(abs(round(d, 4)))}{unit})"
                     for i, (d, label, v) in enumerate(rows, 1))
    top = [label for d, label, _ in rows if abs(abs(d) - abs(rows[0][0])) < 1e-9]
    lead = say(f"{name}에 가장 크게 영향을 주는 조건은 {', '.join(top)}입니다.", f"What moves the {name} most: {i18n.join(top, 'en')}.")
    notes = say(f"조건을 하나씩 {IMPACT}% 올렸을 때 {i18n.josa(name, '이/가')} 얼마나 변하는지 비교했습니다.",
                f"I raised each value by {IMPACT}% of itself, one at a time, and compared how much the {name} changes.")
    if fixed:
        notes += " " + say(f"{i18n.josa(', '.join(fixed), '은/는')} 이 기준으로는 영향이 없습니다.", f"By that measure there is no effect from {i18n.join(fixed, 'en')}.")
    return f"{lead}\n{body}\n{notes}"


def derived(text: str, jobs: Sequence[Job], lang: str) -> Optional[Reply]:
    """A sum over a value the work holds: the name is read as its number, and the rest has to be a whole sum by itself."""
    t = text.lower()
    if not re.search(r"\d", t) or not inquiry._asks(t + ("?" if re.search(r"얼마|몇", t) else "")) or settled.CHANGE.search(t):
        return None
    for job in jobs:
        state = _finish(job.skill, job.state.copy())
        said = [s for s in _spoken(t, job.skill, state) if _number(state.get(s.cid).value) and state.get(s.cid).status == CONFIRMED]
        spans = sorted({(s.start, s.end) for s in said})
        if not spans or len(spans) > 4:
            continue
        put, last, names = "", 0, []
        for a, b in spans:
            c = state.get(next(s.cid for s in said if (s.start, s.end) == (a, b)))
            put += t[last:a] + " " + format(Decimal(repr(c.value)), "f") + (" " if t[b:b + 1].isascii() else "")
            names.append(f"{c.label or c.id} {i18n.number(c.value)}")
            last = b
        put += t[last:]
        for w in sorted(getattr(job.skill, "triggers", ()), key=len, reverse=True):
            put = put.replace(w, " ")
        put = re.sub(r"^\s*(?:서의?|의|the|of the)\s+", "", " ".join(put.split()))
        got = calculator.answer(re.sub(r"\bthe (?=\d)", "", put) + "?", lang)
        if got:
            say = _Words(lang)
            first = re.search(r"\d[\d,]*(?:\.\d+)?", got)
            exact = first.group() if first else ""
            ko, en = f"{', '.join(names)} 기준", f"Based on {i18n.join(names, 'en')}"
            if exact and "." not in exact:  # a whole result says so: nothing was rounded off
                ko, en = f"{ko}이고, 소수점까지 쓰면 {exact}.0", f"{en}; to one decimal it is {exact}.0"
            return Reply("derived", f"{got} " + say(f"{ko}입니다.", f"{en}."), job.ref)
    return None
