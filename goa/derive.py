"""Questions that take a value the work holds one step further, without storing anything:

    a part       "합계의 절반은 얼마야?", "What is half of the total?"
    a split      "착수금 40%, 잔금 60%로 나누면 각각 얼마야?"
    a year       "1년이면 실수령액 얼마야?", "연봉으로는 얼마야?"
    in words     "합계 한글로 써줘", "Write the total in words"
    a movement   "바꾸기 전이랑 얼마나 차이나?", "처음보다 합계가 몇 % 늘었어?"

`tax` reads two corrections said about VAT instead of a rate: "부가세 없이 해줘", "단가는 부가세 포함 가격이야"."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import TYPE_CHECKING, Any, List, Optional

from . import i18n, inquiry, listkinds, log, notes, rounding, settled
from .ontology import Claim, State
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("derive")

_KO_COUNT = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "열": 10}
_EN_COUNT = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PART = lazy(r"의\s*(?:(?P<half>절반|반(?=[은이만의도]|\s|\?|$))|(?P<den>\d{1,4})\s?분의\s?(?P<num>\d{1,4})|(?P<times>\d{1,4}|한|두|세|네|다섯|여섯|열)\s?배)"
             r"|\b(?:(?P<en>half|a third|one third|two thirds|a quarter|one quarter|three quarters|double|twice|triple)|(?P<en_times>\d{1,4}) times)\b(?: of)?(?= (?:the|that|it|my)\b)")
_SHARE = {"half": Fraction(1, 2), "a third": Fraction(1, 3), "one third": Fraction(1, 3), "two thirds": Fraction(2, 3), "a quarter": Fraction(1, 4), "one quarter": Fraction(1, 4),
          "three quarters": Fraction(3, 4), "double": Fraction(2), "twice": Fraction(2), "triple": Fraction(3)}
_ASKED = lazy(r"얼마|몇|뭐|[?？]|알려|보여|계산해|\b(?:what|how much|tell|show|calculate)\b")
_SPLIT = lazy(r"(?:(?<![가-힣])(?P<name>[가-힣]{1,10}?)\s?(?:은|는|이|가|에)?\s*)?(?P<pct>\d{1,3}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로)(?!\s?(?:for\s)?[a-z])|(?:\b(?!(?:and|into|it|to|a|of|the|split|or)\b)(?P<name_en>[a-z]{3,16})(?: of| is|:)? )?(?P<pct_en>\d{1,3}(?:\.\d{1,2})?)\s?(?:%|percent)(?: (?:for )?(?:the |a )?(?!(?:and|or|each|how|of|then)\b)(?P<after>[a-z]{3,16}))?")
_SPLITS = lazy(r"(?:나누|나눠|쪼개|분할|배분)|\b(?:split|divide)|각각|\beach\b")
_YEAR = lazy(r"연봉(?:으로|은|이)|연간|한 ?해|(?<!\d)(?:1|일|한)\s?년(?=이면|치|에|간|동안|으로|\s|$)|(?<!\d)(?P<n>\d{1,3})\s?(?P<u>년|개월|달)(?:이면|치|간|동안)(?!\s*(?:뒤|후))|\b(?:per|a|in a|over a) year\b|\b(?:annual(?:ly)?|yearly)\b|\bfor (?P<en>\d{1,3}) (?P<eu>months|years)\b")
_WORDS = lazy(r"한글(?:로|\s*표기|\s*금액)|말로\s*(?:써|적|읽|풀어)|\bin words\b|\bspell(?:ed)? (?:out|it)\b")
_MOVED = lazy(r"(?:(?P<first>처음|최초|원래|애초|맨 ?처음)|(?:바꾸|바뀌|고치|수정하|변경하|올리|내리|늘리|줄이)기 ?전|(?:(?:수정|변경|정정) ?전|(?<![가-힣])이전)(?![가-힣]*체)|아까|직전|방금)(?:에|값|것|상태)?(?:이?랑|과|와|보다|하고|에 ?비해|대비|에서)?.{0,24}(?:차이|얼마나|몇 ?(?:%|퍼센트|프로|배)|얼마 ?(?:늘|줄|올|내|더|덜|차이))"
               r"|(?:얼마나|얼마|몇 ?(?:%|퍼센트|프로)(?:나)?)\s*(?:더 |덜 )?(?:늘었|늘어났|줄었|줄어들었|올랐|내렸|떨어졌|비싸졌|싸졌|달라졌|변했|차이 ?(?:나|났))"
               r"|\bhow much\b.{0,40}\b(?:go(?:ne)? (?:up|down)|went (?:up|down)|increased?|decreased?|changed?|r[io]sen?|drop(?:ped)?|fall|fell|differ(?:ent)?|more|less)\b.{0,40}|\b(?:difference|compared)\b.{0,30}\b(?:before|(?P<en_first>first|original|start|beginning))\b")
_NO_MOVE = lazy(r"\d ?(?:개|원|%|명|won|units?)|면\s|\b(?:would|if|will)\b|예정|앞으로")
_SINO = "영일이삼사오육칠팔구"
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()


def korean(n: int) -> str:
    """330000 -> "삼십삼만"."""
    if n < 0:
        return "마이너스 " + korean(-n)
    if n == 0:
        return "영"
    out = []
    for i, big in enumerate(("", "만", "억", "조", "경")):
        n, part = divmod(n, 10 ** 4)
        words = "".join(("" if d == 1 and p else _SINO[d]) + ("", "십", "백", "천")[p] for p in (3, 2, 1, 0) for d in [part // 10 ** p % 10] if d)
        if part:
            out.append(("" if words == "일" and big == "만" else words) + big)
    return " ".join(reversed(out)) if n == 0 else ""


def english(n: int) -> str:
    if n < 0:
        return "minus " + english(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (f"-{_ONES[n % 10]}" if n % 10 else "")
    for size, word in ((10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            return f"{english(n // size)} {word}" + (f" {english(n % size)}" if n % size else "")
    return ""


def _num(x: Any) -> Any:
    x = x if isinstance(x, Fraction) else Fraction(str(x))
    return int(x) if x.denominator == 1 else round(float(x), 2)


def _shown(x: Any) -> str:
    return i18n.number(_num(x))


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower().strip()
    if len(t) > 160:
        return None
    say = inquiry._Words(a.lang)
    for kind, read in (("moved", _moved), ("part", _part), ("split", _split), ("year", _year), ("words", _words)):
        got = read(a, t, say)
        if got is not None:
            _log.info("req.%d takes a value further: %s", n, kind)
            return notes.tell(a, text, n, kind, got[0], got[1])
    return None


def _one(a: "Agent", t: str) -> Any:
    hits = rounding.named(t, a) or rounding.main_result(a)
    return hits[0] if hits and not any(settled.another(t, j.skill) for j, _, _ in hits) else None


def _part(a: "Agent", t: str, say: Any) -> Any:
    m = _PART.search(t)
    if not m or not _ASKED.search(t) or settled.CHANGE.search(t) or re.search(r"\d", t[:m.start()] + t[m.end():]):
        return None
    hits = rounding.named(t, a)
    if not hits:
        return None
    g = m.groupdict()
    if g["den"] and not int(g["den"]):
        return None
    f = Fraction(1, 2) if g["half"] else Fraction(int(g["num"]), int(g["den"])) if g["den"] else _SHARE[g["en"]] if g["en"] else \
        Fraction(int(g["en_times"] or (g["times"] if g["times"].isdigit() else _KO_COUNT[g["times"]])))
    job, state, cid = hits[0]
    c = state.get(cid)
    words = re.sub(r"^의\s*", "", m.group()).strip()
    words = "절반" if words == "반" else re.sub(r" of$", "", words)
    return say(f"{c.label or cid} {i18n.number(c.value)}의 {i18n.josa(words, '은/는')} {_shown(Fraction(str(c.value)) * f)}입니다.",
               f"{words[0].upper() + words[1:]} of the {c.label or cid} ({i18n.number(c.value)}) is {_shown(Fraction(str(c.value)) * f)}."), job.ref


def _split(a: "Agent", t: str, say: Any) -> Any:
    if not _SPLITS.search(t) or settled.CHANGE.search(t):
        return None
    parts = [((m.group("name") or m.group("name_en") or m.group("after") or "").strip() or say(f"{i}번째 몫", f"part {i}"), Fraction(m.group("pct") or m.group("pct_en"))) for i, m in enumerate(_SPLIT.finditer(t), 1)][:8]
    ratio = re.search(r"(?<![\d:])(\d{1,3})\s?(?:대|:)\s?(\d{1,3})(?![\d:])", t) if not parts and len(re.findall(r"\d+", t)) == 2 else None
    if ratio and int(ratio.group(1)) + int(ratio.group(2)):
        parts = [(say(f"{i}번째 몫", f"part {i}"), Fraction(int(x) * 100, int(ratio.group(1)) + int(ratio.group(2)))) for i, x in enumerate(ratio.groups(), 1)]
    left = _SPLIT.sub(" ", t)
    hit = next(iter([h for h in rounding.named(re.sub(r"\beach\b|각각", " ", left), a) if h[2] in h[0].skill.produces] or rounding.main_result(a)), None) if len(parts) > 1 else None
    if hit is None or any(p > 100 for _, p in parts):
        return None
    job, state, cid = hit
    c, whole = state.get(cid), sum(p for _, p in parts)
    total = Fraction(str(c.value))
    given: List[Any] = [Fraction(round(total * p / 100)) for _, p in parts]
    if whole == 100 and total.denominator == 1:  # a part of a won goes to the last one
        given[-1] = total - sum(given[:-1])
    rows = ", ".join(f"{name} {_shown(p)}% {_shown(v)}" for (name, p), v in zip(parts, given))
    said = say(f"{c.label or cid} {i18n.josa(i18n.number(c.value), '을/를')} 나누면 {rows}입니다.", f"The {c.label or cid} of {i18n.number(c.value)} splits into {rows}.")
    if whole != 100:
        said += say(f" 비율을 더하면 {_shown(whole)}%라서 {_shown(abs(total - sum(given)))}{'이 남습니다' if whole < 100 else '만큼 넘칩니다'}.", f" The shares add up to {_shown(whole)}%, so {_shown(abs(total - sum(given)))} is {'left' if whole < 100 else 'too much'}.")
    return said, job.ref


def _year(a: "Agent", t: str, say: Any) -> Any:
    m = _YEAR.search(t)
    if not m or not _ASKED.search(t) or settled.CHANGE.search(t) or re.search(r"\d\s?(?:천|만|억|원|won\b)|[₩$]\s?\d", t):
        return None  # "월급 400만원이면 연봉은 얼마야?" has a pay of its own, and is no question about the work there is
    g = m.groupdict()
    count = int(g["n"] or g["en"] or 1)
    months = count * (12 if (g["u"] or g["eu"] or "년") in ("년", "years") else 1)
    pay = m.group().startswith("연봉") or "salary" in t
    for job in [j for j in a._jobs() if getattr(j.skill, "kind", "") == listkinds.SUBS]:
        c = inquiry._finish(job.skill, job.state.copy()).get(job.skill.name + ".total")
        if months and c is not None:
            return say(f"한 달 {i18n.number(c.value)}, {months}개월이면 {_shown(Fraction(str(c.value)) * months)}입니다.", f"{i18n.number(c.value)} a month is {_shown(Fraction(str(c.value)) * months)} over {months} months."), job.ref
    for job in [j for j in a._jobs() if isinstance(j.skill, SpecSkill)]:
        skill, state = job.skill, inquiry._finish(job.skill, job.state.copy())
        if skill.interpret(t, "probe", State(), 0) and skill.name != "payroll" or settled.another(t, skill):
            continue  # "30년이면 월 상환액 얼마야?": the length is a condition of that work
        monthly = [c for c in [*skill._items, *skill.produces] if (skill.name == "payroll" and c.partition(".")[2] in ("base", "gross", "withheld", "net", "overtime_pay")
                                                                 or re.match(r"월 |월세|monthly", skill.label(c))) and state.get(c) is not None and inquiry._number(state.get(c).value)]
        rest = t[:m.start()] + " " + t[m.end():]
        said = [s.cid for s in inquiry._spoken(rest, skill, state) if s.cid in monthly]
        cid = said[0] if said else ("payroll.gross" if pay else "payroll.net") if skill.name == "payroll" else ""
        if not cid or cid not in monthly:
            continue
        c = state.get(cid)
        extra = state.get("payroll.bonus") if cid in ("payroll.base", "payroll.gross") else None
        if extra is not None and inquiry._number(extra.value) and extra.value:   # a bonus is paid once
            base = Fraction(str(c.value)) - (extra.value if cid == "payroll.gross" else 0)
            return say(f"{'기본급' if cid == 'payroll.base' else '보너스를 뺀 세전 급여'} {i18n.number(int(base) if base.denominator == 1 else float(base))}의 {months}개월치에 보너스 {i18n.josa(i18n.number(extra.value), '을/를')} 한 번 더하면 {_shown(base * months + extra.value)}입니다. 매달 같다고 보고 계산했습니다.",
                       f"{months} months at {_shown(base)} plus the bonus of {i18n.number(extra.value)} once come to {_shown(base * months + extra.value)} before tax, taking every month to be the same."), job.ref
        year = say("1년" if months == 12 else f"{months}개월", "a year" if months == 12 else f"{months} months")
        return say(f"{c.label or cid} {i18n.josa(i18n.number(c.value), '은/는')} {year}이면 {_shown(Fraction(str(c.value)) * months)}입니다. 매달 같다고 보고 {i18n.josa(str(months), '을/를')} 곱했습니다.",
                   f"The {c.label or cid} of {i18n.number(c.value)} comes to {_shown(Fraction(str(c.value)) * months)} for {year}, taking every month to be the same."), job.ref
    return None


def _words(a: "Agent", t: str, say: Any) -> Any:
    m = _WORDS.search(t)
    if not m:
        return None
    left = t[:m.start()] + " " + t[m.end():]
    hits = rounding.named(left, a)
    if not hits:
        return None
    job, state, cid = hits[0]
    c = state.get(cid)
    if not isinstance(c.value, int) or abs(c.value) >= 10 ** 15:
        return None
    ko = "한글" in t or say.ko and "words" not in t
    words = korean(c.value) if ko else english(c.value)
    won = isinstance(job.skill, SpecSkill) and any(w in ("won", "원") for i in job.skill.inputs for w in i.get("keywords", ()))
    words += ("원" if ko else " won") if won and cid not in ("invoice.qty",) and (cid in job.skill.produces or "원" in getattr(job.skill, "_items", {}).get(cid, {}).get("keywords", ())) else ""
    return say(f"{c.label or cid} {i18n.josa(i18n.number(c.value), '을/를')} 말로 쓰면 ‘{words}’입니다.", f"The {c.label or cid}, {i18n.number(c.value)}, in words: {words}."), job.ref


_OVER = lazy(r"(?<!처음)(?<!전)(?<!이전)(?<!아까)(?<!원래)(?<!지금)보다|\bthan (?!before|at first|now|the start|originally)")   # one value over another, not over its own past


def _moved(a: "Agent", t: str, say: Any) -> Any:
    m = _MOVED.search(t)
    if not m or _NO_MOVE.search(t) or _OVER.search(t) or settled.CHANGE.search(re.sub(r"(?:바꾸|바뀌|고치|수정하|변경하|올리|내리|늘리|줄이)기 ?전|(?:올|내|늘|줄)[가-힣]*|바뀌|\b(?:changed?|increased?|decreased?|raised?|dropped)\b", " ", t)):
        return None
    hit = _one(a, t)
    if hit is None:
        return None
    job, state, cid = hit
    first = bool(m.group("first") or m.group("en_first"))
    values = inquiry._lines(a.repo, job.ref, [cid]).get(cid) or []
    c = state.get(cid)
    label = c.label or cid
    if not inquiry._number(c.value):
        return None
    before = [x for x in values if inquiry._number(x.value) and x.value != c.value]
    if not before:
        return say(f"{i18n.josa(label, '은/는')} 바뀐 적이 없습니다. 처음부터 {say.exact(job.skill, cid, c.value)}입니다.", f"The {label} has not changed: it has been {say.exact(job.skill, cid, c.value)} from the start."), job.ref
    was = values[0].value if first else before[-1].value
    by = Fraction(str(c.value)) - Fraction(str(was))
    part = f"{_shown(abs(by) / abs(Fraction(str(was))) * 100)}%" if was else ""
    head = say(f"{i18n.josa(label, '은/는')} {i18n.number(was)}에서 {i18n.josa(i18n.number(c.value), '으로/로')} ", f"The {label} went from {i18n.number(was)} to {i18n.number(c.value)}, ")
    if not by:
        return say(f"{i18n.josa(label, '은/는')} 그때와 같은 {i18n.number(c.value)}입니다.", f"The {label} is what it was then: {i18n.number(c.value)}."), job.ref
    return head + say(f"{_shown(abs(by))}{f'({part})' if part else ''} {'늘었습니다' if by > 0 else '줄었습니다'}.", f"{'up' if by > 0 else 'down'} by {_shown(abs(by))}{f' ({part})' if part else ''}."), job.ref


# --- VAT ------------------------------------------------------------------------------------------------------------------------------
_TAX = r"(?:부가세율?|부가 ?가치세|vat|세금|할인율?)"
_WITHOUT = lazy(rf"^\W*(?P<name>{_TAX})(?:은|는|을|를)?\s*(?:없이|빼고|제외하고|제외한 ?(?:금액|값)?(?:으로|로)?|없는 ?걸로|별도로)\s*(?:다시\s*)?(?:계산)?\s*(?:해|하자|줘|부탁)[가-힣 ]*[.!]*$|^\W*(?P<name2>{_TAX})(?:은|는|을|를)?\s*(?:빼|제외해|없애|제거해)\s?(?:줘|주세요|자)\W*$"
                 r"|^\W*(?:please )?(?:remove|drop|leave out|take off|take out|exclude) (?:the )?(?P<en>vat|tax|discount)\W*$|^\W*(?:please )?(?:make it |do it |calculate (?:it )?)?without (?:the )?(?P<en2>vat|tax|discount)\W*$|^\W*no (?P<en3>vat|tax|discount)(?: please)?\W*$")
_INCLUDED = lazy(r"^\W*(?:이건|이거|그거|그건|사실)?\s*(?:부가세|vat)(?:가|를|이)?\s*포함(?:된|한)?\s*(?:가격|금액|단가|값|거)(?:이야|야|이에요|예요|입니다|였어)?[.!]*\s*$|(?:단가|가격|금액|개당 ?(?:가격|금액)?)(?:은|는|이|가|에)?\s*(?:이미\s*)?(?:부가세|부가 ?가치세|vat)(?:가|를|이)?\s*(?:이미\s*)?포함(?:된|한|이)?\s*(?:가격|금액|단가|값|것|거)?(?:이야|야|이에요|예요|입니다|됐어|되어 ?있어|돼 ?있어|이다|임)?[.!]*\s*$"
                 r"|\b(?:unit )?prices? (?:already )?(?:includes?|is inclusive of|has|with) (?:the )?(?:vat|tax)\b|\bvat (?:is )?(?:already )?included in the (?:unit )?price\b")


_OFF = lazy(r"^\W*(?P<name>.{2,20}?)(?:은|는|을|를|도)?\s*(?:빼|없애|제외해|지워|삭제해) ?(?:줘|주세요|자)?\W*$|^\W*(?:please )?(?:remove|drop|take off|leave out|no) (?:the )?(?P<en>[a-z ]{2,24}?)\W*$")


def _optional(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """"배송비 빼줘": a value the work can do without is taken as 0."""
    m = _OFF.match(text.lower().strip())
    name = (m.group("name") or m.group("en")).strip() if m else ""
    for job in a._jobs() if name else ():
        for i in getattr(job.skill, "inputs", ()) if isinstance(job.skill, SpecSkill) and not hasattr(job.skill, "items") else ():
            c = job.state.get(i["id"])
            if "default" in i or i.get("min") != 0 or c is None or not c.value or name not in [x.lower() for x in job.skill.names(i["id"])]:
                continue
            claims = [Claim(i["id"], i["type"], 0, "probe", label=job.skill.label(i["id"]))]
            task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
            return a._correct_open(task, claims, text, n, {}) if task is not None else a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))
    return None


def tax(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower().strip()
    if len(t) <= 60 and not re.search(r"[?？]|\d", t):
        got = _optional(a, text, n)
        if got is not None:
            return got
    if len(t) > 100 or re.search(r"[?？]|\d", t):
        return None
    without, inside = _WITHOUT.match(t), _INCLUDED.search(t)
    if not without and not inside:
        return None
    say = inquiry._Words(a.lang)
    for job in a._jobs():
        skill, state = job.skill, inquiry._finish(job.skill, job.state.copy()) if isinstance(job.skill, SpecSkill) else job.state
        if not isinstance(skill, SpecSkill):
            continue
        rates = {i["id"].rpartition(".")[2].partition("@")[0]: i for i in skill.inputs if i.get("unit") == "%"}
        claims: List[Claim] = []
        if without:
            word = next(w for w in without.groupdict().values() if w)
            item = rates.get("discount" if word.startswith(("할인", "discount")) else "vat")
            if item is None or state.get(item["id"]) is None:
                continue
            claims = [Claim(item["id"], item["type"], 0, "probe", label=skill.label(item["id"]))]
        else:
            vat = state.get(rates["vat"]["id"]) if "vat" in rates else None
            price = [i for i in skill.inputs if re.search(r"\.(?:price|u\d+|a\d+)(?:@\d+)?$", i["id"]) and state.get(i["id"]) is not None and inquiry._number(state.get(i["id"]).value)]
            if vat is None or not inquiry._number(vat.value) or not price:
                continue
            if not vat.value:
                return notes.tell(a, text, n, "tax", say("부가세율이 0%라서 단가를 나눌 것이 없습니다. 값은 그대로입니다.", "The VAT rate is 0%, so there is nothing to take out of the price. Nothing was changed."), job.ref)
            claims = [Claim(i["id"], i["type"], _num_exact(Fraction(str(state.get(i["id"]).value)) * 100 / (100 + Fraction(str(vat.value)))), "probe", label=skill.label(i["id"])) for i in price]
            a._notices.append(say(f"말씀하신 가격에서 부가세 {i18n.number(vat.value)}%를 뺀 값을 단가로 씁니다.", f"I took the {i18n.number(vat.value)}% VAT out of the price you gave."))
        task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
        _log.info("req.%d reads a word about VAT: %s", n, [(c.id, c.value) for c in claims])
        if task is not None:
            return a._correct_open(task, claims, text, n, {})
        return a._correct_main(settled.Reading(skill, claims, []), text, n, bool(a.open_tasks()))
    return None


def _num_exact(x: Fraction) -> Any:
    return int(x) if x.denominator == 1 else float(x)


__all__ = ["answer", "english", "korean", "tax"]
