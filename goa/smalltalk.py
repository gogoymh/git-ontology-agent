"""What is said around the work: "뭘 할 수 있어?", "고마워", "안녕", "요약해줘". Each is answered without a commit of state.

Help is made from the skills the conversation has, so a new spec shows up in it by itself."""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import i18n
from .patterns import lazy
from .inquiry import Job, _finish, _number, _rows, _Words
from .ontology import CONFIRMED
from .skills import Skill
from .specskill import SpecSkill

HELP_CHARS = 1180     # what an answer to "what can you do?" takes at most
_FILL = r"(?:[ㄱ-ㅎㅏ-ㅣ]+|아|어|음|저기|혹시|근데|그럼|그런데|goa|hey|hi|ok|okay|so|well|please|좀|너|넌|네가|니가|정말|진짜|너무|덕분에|(?:도와|알려|찾아|만들어)\s?(?:줘서|주셔서)|여기서|이거|이 ?앱|you)"
_HELP = lazy(rf"^\W*(?:{_FILL}[\s,]+)*(?:(?:뭘|뭐|무엇을?|무슨 ?(?:일|걸?)을?|어떤 ?(?:일|걸|것)을?)\s*(?:할|도와|해 ?줄|처리할)\s*(?:수|줄)?\s*(?:있|주|알)?[가-힣 ]*"
                   r"|(?:도움말|사용법|기능|할 ?수 ?있는 ?(?:일|것|거))(?:을|를|이|은)?\s*(?:좀 )?(?:뭐야|뭐가 ?있어|알려 ?줘|보여 ?줘|알려 ?주세요)?|어떻게 (?:써|쓰는|사용)[가-힣 ]*"
                   r"|what (?:can|do|could) you (?:do|help(?: me)? with|handle|support)[a-z ]*|help(?: me)?|how do(?:es)? (?:i use you|you work|this work|it work)|what are you able to do|your features)\W*$")
_THANKS = lazy(rf"^\W*(?:{_FILL}[\s,]+)*(?:고마워|고맙|감사|땡큐|수고|잘했|훌륭|좋아(?!하| ?진행)|좋네|완벽|최고|thanks?|thank you|thx|great|nice|awesome|perfect|well done|good job|cool)[가-힣a-z ,!~ㅎㅋ^]{{0,24}}\W*$")
_GRATEFUL = lazy(r"고마워|고맙|감사|땡큐|\b(?:thanks?|thank you|thx)\b")
# "great, plan the trip" and "고마워, 이제 출장 잡아줘" ask for work
_WORK = lazy(r"(?:해|아|어|워|춰|꿔|려|와|가|잡아|짜|써|돌려|만들어) ?(?:줘(?!서)|주세요|줄래)|[?？]|왜|얼마|언제|며칠|\b(?:why|how|what|when|plan|make|change|add|remove|show|set|book|find|write|undo|redo|cancel|stop|start|compare|now)\b")
_HELLO = lazy(r"^\W*(?:안녕(?:하세요|하십니까)?|반가워(?:요)?|반갑습니다|하이|헬로|hello|hi|hey|good (?:morning|afternoon|evening))(?:\s*(?:goa|there|요))?\W*$")
_BYE = lazy(r"^\W*(?:잘 ?가|안녕히[가-힣 ]*|다음에 ?(?:봐|보자)|bye|goodbye|see you(?: later)?)\W*$")
_SUMMARY = lazy(r"^\W*(?:(?:지금까지|여태|전체|현재|지금|이제|좀|내용|결과|상황|대화|이거|일|한|작업|값)(?:의|을|를|은)?\s*)*(?:요약|정리)\s?(?:좀 ?)?(?:해|부탁|하면|보여)?\s*(?:줘|주세요|줄래|봐|해)?(?:요)?\W*$"
                      r"|^\W*(?:please )?(?:summari[sz]e|sum up|recap|give me (?:a|the) (?:summary|recap)|summary)(?: (?:it|this|that|everything|the (?:work|results?|conversation)|so far|what (?:we|you) (?:have|did)[a-z ]*))?(?: please)?\W*$")


_LAUGH = lazy(r"[ㅋㅎㅠㅜ]{2,}|\^\^+|[ㅋㅎ](?=\s|$)")
_SUM_UP = lazy(r"^\W*(?:(?:이|그|저|지금|현재|방금|만든|아까|우리)\s+)*(?P<what>[^?？]{1,30}?)(?:을|를|의|은|는|도)?\s*(?:내용|결과|상황|값)?(?:을|를|만|도)?\s*(?:좀|간단히|간단하게|짧게|한 ?줄로|한번|한 ?번)?\s*(?:요약|정리)\s?(?:좀 ?)?(?:해|부탁|하면|본)?\s*(?:줘|주세요|줄래|봐|해)?(?:요)?\W*$")
_SUM_UP_EN = lazy(r"^\W*(?:please |can you |could you )?(?:summari[sz]e|sum up|recap)(?: (?:the|this|that|my|our))? (?P<what>[a-z ]{2,30}?)(?: please| for me)?\W*$")


def _calls(what: str, job: Job) -> bool:
    """Whether `what` is the name of the work of `job` and nothing else."""
    about = {*getattr(job.skill, "triggers", ()), *job.skill.title_on("", job.state).lower().split(), "작업", "업무", "일", "건"}
    left = re.sub(r"(?:을|를|의)$", "", what.strip())
    for w in sorted(about, key=len, reverse=True):
        left = left.replace(w, " ")
    return not left.strip()


def _titles(skills: Sequence[Skill]) -> List[str]:
    return [s.title("") for s in skills if isinstance(s, SpecSkill) and s.name != "own" and "@" not in s.name]


def _example(skill: SpecSkill) -> str:
    return next((e["text"] for e in skill.spec.get("examples", []) if e.get("lang") == skill.lang and skill.owns(e["text"]) and len(e["text"]) < 60), "")


def help_text(skills: Sequence[Skill], lang: str) -> str:
    say = _Words(lang)
    specs = [s for s in skills if isinstance(s, SpecSkill) and s.name != "own" and "@" not in s.name]
    first = next((s for s in specs if s.name == "invoice"), specs[0] if specs else None)
    example = _example(first) if first is not None else ""
    ways = say("값을 바꾸거나 되돌리고, ‘만약 30개면?’처럼 가정해 보고, 표와 CSV로 뽑을 수 있습니다. ‘이익 = 매출 - 원가’처럼 계산식을 직접 정하거나 ‘240의 15%는?’처럼 바로 물어도 됩니다.",
               "You can change or undo a value, try a what-if, and get a table or CSV. Define a formula like “profit = revenue - cost”, or just ask “What is 15% of 240?”.")
    trips = say("출장 일정", "trip plans") if any(s.name == "trip" for s in skills) else ""
    titles = [t for t in [trips, *_titles(skills)] if t]
    start = say(f"예: ‘{example}’.", f"For example: “{example}”.") if example else ""
    room = HELP_CHARS - len(ways) - len(start) - 30
    shown: List[str] = []
    for t in titles:
        if len(", ".join([*shown, t])) > room:
            break
        shown.append(t)
    rest = len(titles) - len(shown)
    more = say(f" 외 {rest}가지", f" and {rest} more") if rest else ""
    return "\n".join(filter(None, [say("이런 일을 할 수 있습니다.", "Here is what I can do."), ", ".join(shown) + more + ".", start, ways]))


_UNITS = ("개", "명", "일", "년", "시간", "개월", "주")


def _next(item: Dict[str, Any], value: Any, ko: bool) -> str:
    """A value near `value` an input could be changed to, written with its unit; "" when none can be made up."""
    if type(value) in (int, float):
        top = item.get("max", 10 ** 15)
        size = 10 ** max(0, len(str(int(abs(value)))) - 2)
        to = value + 1 if abs(value) < 1000 else round(value * 1.1 / size) * size
        if to > top:
            to = value - 1 if value >= 1 else value / 2
        said = i18n.number(int(to) if float(to).is_integer() else round(to, 2))
        words = item.get("keywords", ())
        unit = "%" if item.get("unit") == "%" else ("원" if ko else " won") if item.get("currency") == "KRW" or "원" in words else next((u for u in _UNITS if ko and u in words), "")
        return said + unit
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return (datetime.date.fromisoformat(value) + datetime.timedelta(7)).isoformat()
        except (ValueError, OverflowError):
            return ""
    return ""


def usable(jobs: Sequence[Job], lang: str) -> List[str]:
    """Up to three sentences about the work there is, made of its own names and values: each is read the way it is meant."""
    say, out = _Words(lang), []
    for job in jobs[:2]:
        skill, state = job.skill, job.state
        if not isinstance(skill, SpecSkill) or skill.name == "own":
            continue
        for item in [i for i in skill.inputs if state.get(i["id"]) is not None][:6]:
            c = state.get(item["id"])
            to = _next(item, c.value, say.ko)
            name = re.sub(r"\([^)]*\)$", "", c.label or skill.label(c.id)).strip()
            line = say(f"{i18n.josa(name, '을/를')} {i18n.josa(to, '으로/로')} 바꿔줘", f"change {name} to {to}") if to and name else ""
            got = [x for x in skill.interpret(line, "probe", state, 0) if "#" not in x.id] if line else []
            if [x.id for x in got] == [c.id] and got[0].value != c.value:
                out.append(line)
                break
        ends = [cid for cid in skill.work if state.get(cid) is not None and _number(state.get(cid).value) and skill.names(cid)]
        if ends:
            out.append(say(f"{i18n.josa(state.get(ends[-1]).label or skill.label(ends[-1]), '은/는')} 얼마야?", f"what is the {state.get(ends[-1]).label or skill.label(ends[-1])}?"))
    return out[:3]


def hint(text: str, skills: Sequence[Skill], lang: str, jobs: Sequence[Job] = ()) -> str:
    """What is possible instead of a request no skill does: sentences about the work there is, else the work nearest to its words."""
    say = _Words(lang)
    lines = usable(jobs, lang)
    if lines:
        shown = ", ".join(f"‘{x}’" if say.ko else f"“{x}”" for x in lines)
        return say(f"지금 하던 일에는 이렇게 말하면 됩니다: {shown}.", f"About the work there is, you can say: {shown}.")
    specs = [s for s in skills if isinstance(s, SpecSkill) and s.name != "own"]
    words = {w for w in re.findall(r"[^\W\d_]{2,}", text.lower())}
    near = [s for s in specs if any(w[:2] in m or m in w for w in words if not w.isascii() for m in s._mention_words if len(m) > 1 and not m.isascii())
            or words & {w for m in s._mention_words for w in m.split() if len(w) > 3}]
    picked = [s.title("") for s in near if s.title("")]
    picked = list(dict.fromkeys(picked))[:4]
    if not picked:
        return say("‘뭘 할 수 있어?’라고 물으면 할 수 있는 일을 모두 보여 드립니다.", "Ask “What can you do?” to see everything I can do.")
    return say(f"제가 할 수 있는 일은 {', '.join(picked)} 등입니다. ‘뭘 할 수 있어?’라고 물으면 모두 보여 드립니다.",
               f"What I can do: {', '.join(picked)} and more. Ask “What can you do?” for the full list.")


def summary(jobs: Sequence[Job], lang: str) -> str:
    say = _Words(lang)
    lines = []
    for job in jobs[:6]:
        state = _finish(job.skill, job.state.copy())
        ids = [cid for cid in job.skill.produces if not (cid.startswith("own.") and job.skill.name != "own") and state.get(cid) is not None and state.get(cid).status == CONFIRMED]
        inputs = [c.id for c in state if c.id not in ids and "#" not in c.id and c.status == CONFIRMED and job.skill.names(c.id) and not c.id.startswith("own.f" if job.skill.name == "own" else "own.")]
        said = [say.named(job.skill, state, i, state.get(i).value) for i in inputs[:6]]
        done = [say.named(job.skill, state, i, state.get(i).value) for i in _rows(job.skill, ids, state)[-4:]
                if _number(state.get(i).value) or len(str(state.get(i).value)) < 80]
        title = job.skill.title_on("", job.state)
        lines.append(f"- {title}: " + " / ".join(filter(None, [", ".join(said), ", ".join(done)])) + ("" if job.ref == "main" else say(" (진행 중)", " (in progress)")))
    if not lines:
        return say("아직 끝낸 작업이 없습니다. ‘견적서: 수량 20개, 단가 15000원’처럼 보내면 바로 시작합니다.",
                   "There is no work yet. Send something like “Invoice: 20 units at 15000 won” and I'll start.")
    return "\n".join([say("지금까지의 결과입니다.", "Here is where things stand."), *lines])


def _thanks(t: str) -> bool:
    return bool(_THANKS.match(t)) and not re.search(r"\d", t) and not _WORK.search(t)


def only_thanks(text: str) -> bool:
    """Whether `text` is a thank-you or a laugh and nothing more, which starts no work with a model connected either."""
    t = _LAUGH.sub(" ", " ".join(text.lower().split())).strip()
    if len(t) > 80 or not (t or _LAUGH.search(text)):
        return False
    return not t or _thanks(t) and bool(_GRATEFUL.search(t))


def answer(text: str, skills: Sequence[Skill], jobs: Any, lang: str) -> Optional[Tuple[str, str]]:
    """(kind, answer), or None when `text` is about work. `jobs` is called only for a summary."""
    t = _LAUGH.sub(" ", " ".join(text.lower().split())).strip()
    if len(t) > 80 or not (t or _LAUGH.search(text)):
        return None
    say = _Words(lang)
    if _HELP.match(t):
        return "help", help_text(skills, lang)
    if _SUMMARY.match(t):
        return "summary", summary(jobs(), lang)
    if _LAUGH.search(text) and not t:
        return "talk", say("네, 더 바꾸거나 계산할 것이 있으면 말씀해 주세요.", "Sure. Tell me if there is more to change or work out.")
    m = _SUM_UP.match(t) or _SUM_UP_EN.match(t)
    if m and not re.search(r"\d", t):  # "이 견적 요약해줘": the work it calls by name, and no new piece of it
        there = [j for j in jobs() if _calls(m.group("what"), j)]
        if there:
            return "summary", summary(there, lang)
    if _HELLO.match(t):
        return "talk", say("안녕하세요. 견적, 급여, 대출 같은 계산을 맡겨 주세요. ‘뭘 할 수 있어?’라고 물으면 할 수 있는 일을 보여 드립니다.",
                           "Hello! Hand me a quote, a payslip or a loan to work out. Ask “What can you do?” to see everything.")
    if _BYE.match(t):
        return "talk", say("네, 다음에 또 불러 주세요. 지금까지의 값은 그대로 보관합니다.", "See you! Every value stays as it is.")
    if _thanks(t):
        return "talk", say("도움이 되어 기쁩니다. 더 바꾸거나 계산할 것이 있으면 말씀해 주세요.", "Glad it helped. Tell me if there is more to change or work out.")
    return None
