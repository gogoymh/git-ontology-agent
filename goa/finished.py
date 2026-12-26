"""A message about work that is done and that asks for no new work: "견적 취소해줘", "이 견적 유효한지 확인해줘",
"견적서 문구 써줘", and "수량을 바꿔줘" with no value. Each is answered from what main holds; opening the work again would
leave a second piece of it nobody asked for.

A change without a value is asked back. What it waits for is a trailer of that answer (`Waits`), so only the next message
can answer it, after a restart too."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from . import i18n, inquiry, log, notes, settled
from .patterns import later, lazy
from .intake import Message, whole
from .ontology import CONFIRMED, IN_PROGRESS, INVALID
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("finished")
listing = later("listing")

_STOP = lazy(r"취소|그만|중단|멈춰|철회|없던 ?(?:걸|일|것)|\b(?:cancel|stop|abort|drop|forget|call off)\b")
_STOP_NOT = lazy(r"바꾼|바꿨|변경|수정|정정|방금|아까|직전|마지막|수수료|취소율|할인|부가세|세금|휴일|쉬는 ?날|서비스|\b(?:change|correction|last|fee|undo|discount|vat|tax|holiday)\b|\d")
_CHECK = lazy(r"(?:유효|맞는지|맞나|맞는 ?지|맞게|정확한지|제대로|틀린|이상 ?(?:없|한)|괜찮은지|문제 ?없|검산|검토|점검)[가-힣 ]*(?:확인|봐|알려|검토|점검|해|[?？])|(?:다시 )?(?:확인|검토|검산|점검)(?:해|만) ?(?:줘|주세요|봐|부탁)"
                    r"|\b(?:double[- ]?check|verify|check|review|confirm)\b|\bis (?:the|this|that|my) .*\b(?:valid|right|correct|ok|okay)\b")
_WRITE = lazy(r"(?:문구|이메일|메일|안내문|본문|메시지|문자|카톡|공지|소개글)(?:[을를로에의]|으로)?.*(?:써|쓰|작성|만들|적어|정리|뽑아|초안)[가-힣 ]*|(?:써|작성|만들).{0,8}(?:문구|이메일|메일|안내문|본문|메시지)"
                    r"|\b(?:write|draft|compose|make|prepare|give me)\b.*\b(?:e-?mail|message|letter|text|wording|note|cover)\b")
_CHANGE = lazy(r"^\W*(?P<name>.{1,40}?)(?:은|는|을|를|도|만)?\s*(?:좀 |다시 |한번 )*(?:바꿔|바꾸고 ?싶|바꿀|변경|수정|고쳐|고치고 ?싶|조정|정정|늘려|줄여|올려|내려|높여|낮춰|깎아|늘리고 ?싶|줄이고 ?싶|(?:인상|인하)해)[가-힣 ]*[.!~]*\s*$"
                     r"|^\W*(?:please |i want to |i['’]d like to |can you |let['’]?s )*(?:change|update|adjust|edit|modify|correct|fix|increase|decrease|raise|lower|reduce|cut) (?:the |my |our )?(?P<en>[a-z][a-z' -]{1,40}?)(?: please)?\W*$")
_DISCOUNT = lazy(r"^\W*(?P<ko>할인|세일|디씨)(?:을|를|도)?\s*(?:좀 |조금 |더 )*(?:해|적용해|넣어|부탁해?)\s?(?:줘|주세요|줄래요?|요)?\W*$|^\W*(?:please |can you |could you )*(?:give|apply|add|make) (?:me |us |them )?(?:a |some )?discount(?: please)?\W*$|^\W*(?:please )?discount (?:it|this)\W*$")
_AMOUNT = lazy(r"^\W*(?:(?:음|아|어|그럼|네|응|그냥|ok|okay|make it|to|it['’]s)[\s,]+)*(?P<v>[-−]?[₩$]?\d[\d,.]*\s?(?:천만|백만|십만|만|천|억|k|m)?\s?(?:%p?|퍼센트|[가-힣]{0,3}?|[a-z]{0,10}))(?:으로|로|요|이요|예요|이에요|입니다|이야|야)?(?:\s*(?:해 ?(?:줘|주세요)|바꿔 ?(?:줘|주세요)|할게요?|부탁[가-힣]*|please))?\W*$")


_HAND = lazy(r"(?:메시지|메일|이메일|문자|카톡|편지)(?:로|으로)\s|\b(?:as|into) an? (?:message|e-?mail|letter|text)\b")


def _unit(skill: Any, cid: str, value: Any, ko: bool) -> str:
    """What a value is counted in, after it: "%", "개", "원"."""
    item = getattr(skill, "_items", {}).get(cid, {})
    words = item.get("keywords", ())
    if type(value) not in (int, float):
        return ""
    return str(item["unit"]) if item.get("unit") == "%" else "" if not ko else "개" if "개" in words else "원" if "원" in words else ""


def _held(a: "Agent", text: str, running: bool = False) -> List["inquiry.Job"]:
    """The finished work `text` calls by name, and with `running` the work that still runs too; none when it is also about
    other work, or work that is not there."""
    jobs = [j for j in a._jobs() if isinstance(j.skill, SpecSkill) and (running or j.ref == "main")]
    held = [j.skill for j in jobs]
    own = settled.owners(a.skills, text)
    own = [s for s in own if s.name in {h.name for h in held}] or own   # a quote of several items is called "견적" too
    if any(s.name not in {h.name for h in held} for s in own) or any(settled.another(text, s) for s in own):
        return []
    named = [s for s, _ in settled.called(text, [(j.skill, j.state) for j in jobs])]
    alone = running or not a.open_tasks()
    if not named and not own and len(held) == 1 and alone and re.search(r"(?:^|\s)(?:이거|이것|그거|이 ?결과|이 ?내용|결과|this|it|the result)", text.lower()):
        named = held
    if not named and not own and held and alone and _HAND.search(text.lower()):   # what was done last
        named = [j.skill for j in sorted(jobs, key=lambda j: max((notes.request_of(c.from_) for c in j.state if j.skill.names(c.id)), default=0))[-1:]]
    return [j for s in named for j in jobs if j.skill is s]


def _values(job: "inquiry.Job", say: "inquiry._Words") -> Tuple[List[str], List[str]]:
    """(the conditions, the results that matter) of finished work, each as "합계 금액 330,000"."""
    skill, state = job.skill, inquiry._finish(job.skill, job.state.copy())
    row = lambda cid: say.named(skill, state, cid, state.get(cid).value) + _unit(skill, cid, state.get(cid).value, say.ko)  # noqa: E731
    there = lambda cid: state.get(cid) is not None and state.get(cid).status == CONFIRMED and state.get(cid).value is not None  # noqa: E731
    results = [c for c in skill.produces if there(c) and inquiry._number(state.get(c).value)]
    return [row(i["id"]) for i in skill.inputs if there(i["id"])], [row(c) for c in results]


def _again(job: "inquiry.Job") -> bool:
    """Whether computing every result once more gives what is stored."""
    fresh = job.state.copy()
    ids = [c for c in job.skill.produces if fresh.get(c) is not None]
    for cid in ids:
        fresh.get(cid).status = INVALID
    inquiry._finish(job.skill, fresh)
    return all(settled.same(fresh.get(c), job.state.get(c)) for c in ids)


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower()
    if len(t) > 200:
        return None
    say = inquiry._Words(a.lang)
    if _STOP.search(t) and not _STOP_NOT.search(t):
        if listing.of_item(a, t):
            return None
        kind = "stop"
    elif _WRITE.search(t) and not re.search(r"\d", t):
        kind = "write"
    elif _CHECK.search(t) and not re.search(r"\d", t):
        kind = "check"
    else:
        return None
    jobs = _held(a, text, kind != "stop")
    if not jobs:
        return None
    if kind != "stop" and inquiry._spoken(t, jobs[0].skill, jobs[0].state) and kind == "check":
        return None  # "합계 확인해줘" asks for a value
    out = []
    for job in jobs[:3]:
        title = job.skill.title_on("", job.state)
        given, got = _values(job, say)
        if kind == "stop":
            out.append(say(f"{i18n.josa(title, '은/는')} 이미 끝난 작업이라 멈출 일이 없습니다. 값은 그대로 두었습니다: {', '.join(got[-2:])}. 마지막에 바꾼 값을 되돌리려면 ‘방금 바꾼 거 취소해줘’라고 보내 주세요.",
                           f"The {title} is done already, so there is nothing to stop. Its values stay: {', '.join(got[-2:])}. To take back the last change, say “undo the last change”."))
        elif kind == "check":
            same = _again(job)
            verdict = say("모든 값을 다시 계산했고 저장된 결과와 같습니다." if same else "다시 계산한 값이 저장된 결과와 다릅니다. 조건을 다시 말씀해 주시면 새로 계산합니다.",
                          "I computed every value again and it matches what is stored." if same else "Computing it again gives something else than what is stored. Tell me the conditions again and I'll redo it.")
            until = say(" 유효 기간은 말씀하신 적이 없어 정해져 있지 않습니다.", " No expiry date was ever given for it.") if re.search(r"유효|valid", t) else ""
            out.append(f"{title}: {verdict}{until}\n" + say("조건: ", "Conditions: ") + ", ".join(given) + "\n" + say("결과: ", "Results: ") + ", ".join(got))
        else:
            if job.ref != "main":   # before the text, not in it: the text is copied as it is
                out.append(say(*inquiry._OPEN_NOW))
            out.append(say(f"{title} 문구입니다. 그대로 복사해 쓰세요.\n\n안녕하세요.\n요청하신 {title} 내용을 보내 드립니다.\n\n", f"Here is the text for the {title}, ready to copy.\n\nHello,\n\nHere is the {title} you asked for.\n\n")
                       + "\n".join(f"- {x}" for x in [*given, *got]) + say("\n\n확인하시고 궁금한 점은 회신해 주세요.\n감사합니다.", "\n\nPlease reply if you have any questions.\n\nBest regards,"))
    return notes.tell(a, text, n, kind, "\n\n".join(out), jobs[0].ref)


# --- a change without a value ------------------------------------------------------------------------------------------------
def _input(a: "Agent", name: str) -> Optional[Tuple["inquiry.Job", str]]:
    """The one input of the work there is that `name` calls, and nothing else."""
    name = name.strip().lower()
    hits = []
    for job in a._jobs():
        if not isinstance(job.skill, SpecSkill):
            continue
        t, about = name, {w for w in job.skill.triggers} | set(job.skill.title_on("", job.state).lower().split())
        for item in job.skill.inputs:
            for x in sorted({x.lower() for x in job.skill.names(item["id"])} | {w for w, cid in job.skill.part_names().items() if cid == item["id"]}, key=len, reverse=True):
                span = settled._at(x, t)
                left = (t[:span[0]] + " " + t[span[1]:]).split() if span else ["?"]
                if all(w in about or w.rstrip("의서") in about or w in ("값", "값을", "the", "of") for w in left):
                    hits.append((job, item["id"]))
                    break
    ids = {cid for _, cid in hits}
    return hits[0] if len(ids) == 1 else None


def ask_value(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """"수량을 바꿔줘": to what?"""
    t = text.lower()
    m = _CHANGE.match(t) if not re.search(r"\d|[?？]", t) else None
    less = _DISCOUNT.match(t) if m is None else None   # "할인 좀 해줘": how much?
    hit = _input(a, m.group("name") or m.group("en")) if m else _input(a, "할인율" if less.group("ko") else "discount") if less else None
    if hit is None:
        return None
    job, cid = hit
    skill, c = job.skill, job.state.get(cid)
    if skill._read(skill._items[cid], text) is not None:
        return None
    say, label = inquiry._Words(a.lang), skill.label(cid)
    now = say.value(skill, cid, c.value) if c is not None and c.value is not None else ""
    options = skill._items[cid].get("options") or []
    choice = say(f" {', '.join(str(skill.shown(cid, o)) for o in options)} 가운데 골라 주세요.", f" Pick one of {', '.join(str(skill.shown(cid, o)) for o in options)}.") if options else ""
    return notes.tell(a, text, n, "value", say(f"{i18n.josa(label, '을/를')} {'무엇으로' if options else '얼마로'} 바꿀까요?" + (f" 지금은 {now}입니다." if now else "") + choice,
                                               f"What should the {label} be?" + (f" It is {now} now." if now else "") + choice), job.ref, Waits=cid)


_YES = lazy(r"^\W*(?:응|네|예|넵|넹|ㅇㅇ|맞아|맞아요|맞습니다|그래|그래요|어|yes|yep|yeah|yup|right|correct|that['’]s right)(?:[\s,]*(?:맞아|맞아요|맞습니다|그래|it is|that['’]s right))?[\s.!~]*$")


def _held_value(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """A reply to work that waits for one value: "응" to the number it showed, or the value alone ("180")."""
    waiting = [(x, state, [i["id"] for i in x.skill.inputs if state.get(i["id"]) is not None and state.get(i["id"]).status == IN_PROGRESS])
               for x in a.open_tasks() if isinstance(x.skill, SpecSkill) for state in [a.repo.read_state(x.branch)]]
    waiting = [w for w in waiting if w[2]]
    m, yes = _AMOUNT.match(text.lower()), _YES.match(text.lower())
    if len(waiting) != 1 or not (m or yes):
        return None
    task, state, ids = waiting[0]
    if m and len(ids) > 1 and [c for c in task.skill.interpret(text, "probe", state, 0) if c.id in ids]:
        return None   # its unit says which one it is
    said = m.group("v") if m else state.get(ids[0]).source_ref
    if len(ids) > 1 or not re.search(r"\d", said):
        return None
    job = inquiry.Job(task.skill, state, task.branch)
    return _put(a, job, ids[0], said, text, n)


def given_value(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """The value the last answer asked for."""
    if len(text) > 60:
        return None
    held = _held_value(a, text, n)
    if held is not None:
        return held
    waits = notes.last(a).get("Waits", "")
    job = next((j for j in a._jobs() if waits and isinstance(j.skill, SpecSkill) and waits in j.skill._items), None)
    if job is None:
        return None
    skill, item = job.skill, job.skill._items[waits]
    m = _AMOUNT.match(text.lower())
    if item["parse"] == "number" and m:
        return _put(a, job, waits, m.group("v"), text, n)
    if item["parse"] != "number" and skill._read(item, text) is not None:
        return _put(a, job, waits, "", text, n)
    return None


def _put(a: "Agent", job: "inquiry.Job", waits: str, value: str, text: str, n: int) -> Optional[List["Answer"]]:
    """`value` (or what `text` names) for the input `waits` of the work `job`, as a correction."""
    skill, main, label = job.skill, job.state, job.skill.label(waits)
    said = str(text)
    if value:
        said = f"{label}: {value}" if re.search(r"\(", label) else inquiry._Words(a.lang)(f"{i18n.josa(label, '을/를')} {value}로 바꿔줘", f"change the {label} to {value}")
    claims = [c for c in skill.interpret(said, "probe", main, 0) if c.id == waits]
    refused = [] if claims else skill.refused(said, main)
    if not claims and not refused:
        return None
    _log.info("req.%d gives the %s the last answer asked for", n, waits)
    if not claims:
        return notes.tell(a, text, n, "value", " ".join(refused), job.ref, Waits=waits)
    left = Message(said, whole(text), getattr(text, "redacted", False))
    task: Any = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, claims, left, n, {})
    return a._correct_main(settled.Reading(skill, claims, []), left, n, bool(a.open_tasks()))
