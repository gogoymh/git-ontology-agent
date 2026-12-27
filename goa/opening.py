"""Whether a message opens new work, or only talks about it: "견적이 너무 비싸서 고민이야", "what does a mortgage mean?".

The word for some work is not a request for it. `opens` is the one place that decides: work begins with a word that asks for
it ("견적서 만들어줘", "plan the event"), with its name and a colon ("급여 계산: ..."), with its name alone ("부산 출장"), or with
a value one of its inputs reads ("대출 3억 30년"). Anything else gets an answer that says what the work is made of and how to
begin it, and computes nothing: no default value ever stands in for something nobody asked."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional

from . import i18n, inquiry, log, notes, settled, speech
from .ontology import State
from .patterns import later, lazy
from .skills import CalendarSkill, TripSkill
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("opening")
handover = later("handover")

_ASKED_KO = lazy(r"(?:계산|산출|산정|추산|추정|작성|준비|정리|계획|관리|배분|보충|검토|분석|비교|견적|예약|정산|생성|시작|진행|처리|확인|요청|설계|구성|편성|배차)\s?(?:을|를|도|좀|서)?\s?(?:다시 |새로 |한번 |좀 )*(?:해|부탁|하자|하고|할래|할게|해야|하려|하고 ?싶|시켜|돌려|내|봐|필요)"
                 r"|(?:만들|짜|세워|뽑|잡아|맡|꾸려|그려|써|작성해|내|보내|돌려|구해|맞춰|나눠|시작해|끝내|챙겨|해)(?:어|아)?\s?(?:줘|주세요|주라|줄래|주실|주시|봐|보자|둬|달라|드려|야 ?(?:해|돼|하|되)|놓)"
                 r"|(?:만들|짜|세우|뽑|잡|꾸리|보내|구하|하)(?:자|고 ?싶|려고|려 ?해|기로|려면)|부탁|필요(?:해|합|하)|원해|(?:줘|주세요|줄래요?)\W*$|알려|보여|할까|얼마")
_ASKED_EN = lazy(r"^\W*(?:(?:please|ok|okay|and|also|so|then|now|hi|hello|hey|goa|great|thanks|just|can you|could you|will you|would you|i want(?: you)? to|i need(?: you)? to|i['’]d like(?: you)? to|we need to|we want to|let['’]?s|help me(?: to)?)[\s,]+)*"
                 r"(?:calculate|compute|work out|figure out|make|create|plan|prepare|draft|write|build|set up|schedule|estimate|run|do|give me|give us|get me|show|tell me|book|organi[sz]e|start|check|split|order|arrange|draw up|send|reserve|open|begin|recompute|redo|generate|outline|find|i need|we need|i want|i['’]d like|handle|manage|launch|recruit|hire|review|budget|move)\b"
                 r"|\bplease\b\W*$|\bfor me\b|\bhow (?:much|many|long)\b|\bcan (?:you|i|we)\b|\b(?:need|want)s? (?:an?|the|some)\b")
# What is asked for is no work of ours, though the word for it is there: "채용 공고 써줘", "급여 인상 메일 써줘", "페인트 색 추천해줘".
_ELSE = lazy(r"공고|추천|맛집|번역|소개|메일|이메일|문자(?!\w*표)|편지|사유서|뜻|의미|차이|설명|정의|개념|원리|방법|이유|후기|느낌|기분|어땠|어떤지|어때|소식|뉴스|이미지|그림|로고|포스터|노래|농담|규정|궁금|제도|법률"
             r"|\b(?:e-?mail|letter|message|translate|recommend\w*|suggest\w*|meaning|mean|means|define|definition|explain|difference|how (?:do|does|did|to)|why|joke|poem|story|news|poster|logo|colou?rs?|opinion|policy|rules?)\b")
_DEFINE = lazy(r"뜻|의미|무슨 ?말|(?:이|가|은|는)?\s*(?:뭐야|뭐예요|뭐지|뭔가요|뭔지|뭐냐|무엇|뭔데|뭘까)|개념|정의|설명|원리|차이|\bwhat (?:is|are|does|do)\b|\bwhat['’]?s\b|\bmean(?:s|ing)?\b|\bdefin|\bexplain\b|\bhow (?:do|does) .* work\b|\bdifference\b")
# "견적서 쓰는 법 알려줘", "what goes in an invoice?": the values it takes are the answer, and no work is asked for
_HOW = lazy(r"(?:쓰|작성하|만드|내|적|계산하|짜|세우|구하)는 ?(?:법|방법|요령)|작성 ?(?:법|방법|요령)|계산 ?(?:법|방법)|(?:뭘|무엇을?|뭐를?|어떤 ?(?:걸|것을?|내용을?|항목을?)) ?(?:적|써|쓰|넣|담|포함|준비)|어떻게 ?(?:쓰|써|작성|만들|만드|적)(?:는|어|지|야|나|면|해|하|죠|ㄴ|$|\W)"
             r"|\bhow (?:do|can|should|would|to|does)\b(?: (?:i|we|you|one))? (?:write|make|create|prepare|fill|draft|calculate|work out|put together)\b|\bwhat (?:goes|should go|do i put|should i (?:put|write|include)|(?:should|does|must|do) .{1,30} (?:include|contain|need))\b")
_WORTH = lazy(r"(?:얼마(?:나|쯤|정도)?|몇 ?(?:원|만원|퍼센트))\s*(?:이?야|예요|에요|이에요|인가요|일까요?|지|죠|나와요?|나올까요?|나오나요?|돼요?|되나요?|될까요?|들어요?|드나요?|내요?|내야 ?(?:해|돼|하나요)요?|받아요?|받을 ?수 ?있어요?)\s*[?？]*\W*$|어떻게 ?(?:계산|구|산정|산출)(?:해|하|돼|되)[가-힣 ]*\W*$|\bhow (?:is|are) .{2,40} (?:calculated|worked out|computed|figured out)\b|^\W*how much (?:is|are|would|will|does|do) [^\d]{2,60}\W*$")
_TOLD = lazy(r"(?:았|었|였|했|갔|왔|됐|났|웠|렸|졌|겼|꼈|봤|샀|썼|줬)(?:어요?|다|습니다|네요?|지요?|죠|음|는데요?|고요?|거든요?|더라고요?|던|잖아요?)(?=[\s,.!?~]|$)|피곤|힘들|지겨|싫|고민|걱정|짜증|기분|비싸서|비싸네|길어|많아서|때문에|말까|지쳤|답답|어제|지난 ?(?:주|달)|\b(?:yesterday|last (?:week|month)|tired|sick|late|went|was|were|did|had|hated?|loved?|boring|annoy\w*|worried|fought|talked)\b")
_COLON = lazy(r"^\W*(?P<head>[^:：\n]{1,40})[:：]\s*(?P<body>\S[^\n]*)")
_MEETING = lazy(r"몇 ?시|언제|일정|시간|확인|있(?:어|나|니|는지|습니까|을까)|알려|보여|조회|잡혀|캘린더|\b(?:when|what time|schedule|scheduled|calendar|check|look up|tell me|show|do i have|do we have|is there|any|remind)\b")
_PLAIN_KO = lazy(r"(?:이|이번|다음|다음주|달|주|새|우리|팀|좀|그|한|번|건|서|내일|오늘|모레|올해|내년|사내|회사|고객|[가-힣]{1,3}사|월|분기|상반기|하반기|일정|계획|준비|계산|작업|업무|표|안|보고서|리포트)")


def _reads(skill: Any, text: str) -> bool:
    """Whether `text` says a value of an input of `skill`."""
    t = text.lower()
    if not isinstance(skill, SpecSkill):
        return False
    scan = skill._numbers(t)
    if scan.read or scan.changes or [r for r in scan.refused if r[0]] or scan.loose:
        return True
    # a choice is only a value beside something said of it: its own name may be a word of the work ("프로젝트 회의")
    names = [w for w in skill.triggers]
    for w in sorted(names, key=len, reverse=True):
        t = t.replace(w, " ")
    return any(c.value is not None for c in skill.interpret(t, "probe", State(), 0))


def _alone(skill: Any, t: str) -> bool:
    """Whether `t` is the name of the work and next to nothing else: "부산 출장", "office move next month"."""
    if "?" in t or "？" in t or len(t) > 60 or _TOLD.search(t):
        return False
    words = re.findall(r"[^\W_]+", t)
    if not words or len(words) > 6:
        return False
    if t.isascii():
        return not re.search(r"\b(?:i|we|he|she|they|it|my|me|us|him|her|them|is|are|am|was|were|has|had|makes?|feels?|looks?|sounds?|seems?|the .* (?:is|are))\b", t)
    last = words[-1]
    ends = re.search(r"(?:다|요|어|아|야|네|지|해|까|죠|음|서|고|면|데|군|래|냐|니|워|돼|겨|쳐|져|려|써)$", last) and not any(last.endswith(w) for w in (*getattr(skill, "triggers", ()), "출장", "여행", "예산안", "보고서", "순서"))
    return not ends


def _headed(skill: Any, t: str) -> bool:
    """Whether `t` opens with the name of the work and a colon: what follows is about it, read or not."""
    m = _COLON.match(t)
    return bool(m and skill.owns(m.group("head")))


def opens(text: str, skill: Any) -> bool:
    """Whether `text`, which names the work of `skill`, asks for it."""
    t = " ".join(text.lower().split())
    if skill.fallback or not isinstance(skill, (CalendarSkill, TripSkill, SpecSkill)):
        return True
    if isinstance(skill, CalendarSkill):  # "월요일 회의 때", "I'm tired of the meetings"
        if re.search(r"뜻|의미|개념|정의|\bmean(?:s|ing)?\b|\bdefin|\bwhat (?:is|are) (?:an? )?meetings?\b", t) or re.search(r"회의 ?때|(?:회의|미팅) ?준비|\bprepar\w+ (?:for )?(?:the |a |my )?meeting|어땠|요약|\b(?:how was|summar\w+)\b", t):
            return False
        return bool(_MEETING.search(t) or "?" in t or "？" in t) or not _TOLD.search(t) and bool(_ASKED_KO.search(t) or _ASKED_EN.search(t) or re.search(r"취소|\b(?:cancel|tomorrow)\b|내일", t))
    if _headed(skill, t):
        return True
    if isinstance(skill, TripSkill):  # its own `owns` leaves questions about anything else out already
        return not re.search(r"맛집|날씨|관광|명소|뜻|의미|\b(?:weather|restaurants?|sights|mean)\b", t) and not (
            _TOLD.search(t) and not (_ASKED_KO.search(t) or _ASKED_EN.search(t)))
    reads = _reads(skill, text)
    if not reads and _WORTH.search(t) and not re.search(r"만들|짜 ?줘|작성|세워|뽑아|\b(?:make|create|plan|draft|prepare)\b", t):
        return False   # "대출 이자 얼마야?": the values it takes are the answer, not a sum of usual ones
    if (_DEFINE.search(t) or _HOW.search(t)) and not reads:
        return False
    if reads and not (_TOLD.search(t) and not (_ASKED_KO.search(t) or _ASKED_EN.search(t))):
        return True
    asked = _ASKED_EN.search(t) if t.isascii() else _ASKED_KO.search(t)
    if asked and not _ELSE.search(_without(skill, t)):
        return not (_TOLD.search(t) and "?" in t)
    return _alone(skill, t) and not _ELSE.search(_without(skill, t))


def _without(skill: Any, t: str) -> str:
    """`t` without the names of the work, which may hold a word for something else ("구매 전환 규칙")."""
    title = getattr(skill, "spec", {}).get("title", "")
    names = [*getattr(skill, "triggers", ()), *([str(v).lower() for v in title.values()] if isinstance(title, dict) else [])]
    for w in sorted(names, key=len, reverse=True):
        t = t.replace(w, " ")
    return t


def starter(skill: Any) -> str:
    """A message that begins the work, from the examples of its spec; its numbers are written without commas."""
    rows = [e["text"] for e in skill.spec.get("examples", []) if e.get("lang") == skill.lang and e.get("expect") and skill.owns(e["text"]) and len(e["text"]) < 70] if isinstance(skill, SpecSkill) else []
    rows.sort(key=lambda x: (not re.search(r"[:：]", x), -len(x)))
    return re.sub(r"(?<=\d),(?=\d{3})", "", rows[0]) if rows else ""


def answer(a: "Agent", text: str, n: int, skill: Any) -> Optional[List["Answer"]]:
    """What a message that names work without asking for it gets; None when it opens the work."""
    of = _there(a, text, skill)
    if of is None and opens(text, skill):
        return None
    say, t = inquiry._Words(a.lang), text.lower()
    if of is not None:
        _log.info("req.%d says no value of a %s that can be used, and there is one: nothing opened", n, skill.name)
        return notes.tell(a, text, n, "talk", say(f"말씀하신 내용을 어디에 반영할지 알 수 없어 {i18n.josa(of, '은/는')} 그대로 두었습니다. 바꿀 항목 이름과 값을 함께 말씀해 주세요.",
                                                  f"I can't tell what that changes, so the {of} stays as it is. Tell me the name of the value to change and the new value."))
    _log.info("req.%d names %s but asks for no work: nothing opened", n, skill.name)
    if isinstance(skill, CalendarSkill):
        return notes.tell(a, text, n, "talk", say("회의에 관한 말씀이라 일정은 조회하지 않았습니다. 내일 회의 시간이 필요하면 ‘내일 회의 몇 시야?’라고 물어 주세요.",
                                                  "I looked nothing up, since you did not ask for the meeting time. Ask “When is tomorrow's meeting?” to get it."))
    if isinstance(skill, TripSkill):
        return notes.tell(a, text, n, "talk", say("출장 일정은 새로 짜지 않았습니다. 일정이 필요하면 ‘부산 출장 계획 짜줘’처럼 말씀해 주세요.",
                                                  "I planned no trip, since you did not ask for one. Say “Plan a Busan trip” when you want one."))
    return notes.tell(a, text, n, "talk", " ".join(filter(None, [_about(skill, say, bool(_DEFINE.search(t) or _HOW.search(t) or _WORTH.search(t))), _start_with(skill, say)])))


_RESULT_OF = lazy(r"(?:총액|합계|총합|결과|세액)의\s|\b(?:of|from) the [a-z ]{0,20}(?:total|result|sum)\b")


def _there(a: "Agent", text: str, skill: Any) -> Optional[str]:
    """The title of the `skill` work there is when `text` ("견적 총액의 10%를 상여금으로 해줘") speaks of its result and says no value a new
    one could begin with; else None. A second piece made of nothing but usual values is never what is asked for."""
    if not isinstance(skill, SpecSkill) or not _RESULT_OF.search(text.lower()):
        return None
    job = next((j for j in a._jobs() if j.skill.name == skill.name), None)
    if job is None or any(c.value is not None for c in skill.interpret(text, "probe", State(), 0)):
        return None
    return job.skill.title_on("", job.state)


_ANOTHER = lazy(r"새로|새 |새로운|또 |하나 ?더|한 ?(?:개|건|장|부) ?더|다른|별도|따로|추가로|두 ?번째|\b(?:another|new|second|separate|different|one more|other)\b")
_IN = lazy(r"(영어|영문)|(한국어|한글|국문)|\bin (english)\b|\bin (korean)\b")


_NEW_ONE = lazy(r"(?:새로|새롭게|새|또|다른|하나 ?더|별도로?|따로|추가로)\s[가-힣 ]{0,12}?(?:만들|작성|뽑|짜)|(?:하나|한 ?(?:개|건|장|부)) ?더 ?(?:만들|작성|뽑|짜)|^\W*(?:please |now )*(?:make|create|write|draft|prepare|start|begin)(?: me| us)? (?:a new|another|a second|one more|a separate)\b")


def anew(text: str, skills: Any, open_: Any) -> bool:
    """Whether `text` asks for one more piece of a work that runs: its values are no corrections of the one there is."""
    if len(text) > 400 or not _NEW_ONE.search(text.lower()):
        return False
    own = settled.owners(skills, text)
    return len(own) == 1 and isinstance(own[0], SpecSkill) and any(t.skill.name == own[0].name for t in open_)


def again(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """What a message gets that calls work by its name and says no value of it, when there is such work: that work is shown,
    and no second piece with nothing but usual values is begun ("견적 내용 정리해서 줘"). Asking for another one is said so."""
    t = text.lower()
    if len(t) > 80 or re.search(r"\d", t) or _ANOTHER.search(t) or _COLON.match(t):
        return None
    own = settled.owners(a.skills, text)
    if len(own) != 1 or type(own[0]) is not SpecSkill or not opens(text, own[0]) or _reads(own[0], text):
        return None
    job = next((j for j in a._jobs() if j.skill.name == own[0].name), None)
    if job is None:
        return None
    m = _IN.search(t)
    code = ("en" if m.group(1) or m.group(3) else "ko") if m else "ko" if inquiry._Words(a.lang).ko else "en"
    _log.info("req.%d calls %s by name and says no value: shown, nothing opened", n, job.skill.name)
    if not m:
        a._notices.append(inquiry._Words(a.lang)("하나 더 만들려면 새 값과 함께 ‘새로 만들어줘’라고 말씀해 주세요.", "To make another one, say “a new one” with its values."))
    return handover._shown(a, text, n, [job], code)


def _about(skill: SpecSkill, say: "inquiry._Words", asked: bool) -> str:
    title = skill.kind_title
    made = [c["id"] for c in skill.spec["claims"]]
    ends = [skill.label(c) for c in made if skill.work[c]["type"] == "Decision" and not (isinstance(skill.work[c]["value"], dict) and "format" in skill.work[c]["value"])][-1:] or [skill.label(made[-1])]
    names = [skill.label(i["id"]) for i in skill.inputs[:5]]
    if asked:
        return say(f"{i18n.josa(title, '은/는')} {i18n.josa(', '.join(names), '을/를')} 넣어 {i18n.josa(ends[0], '을/를')} 구하는 일입니다." if names else f"{title} 작업입니다.",
                   f"{title}: it works out the {ends[0]} from {i18n.join(names, 'en')}." if names else f"{title}.")
    return say(f"말씀만 하신 것으로 보고 {title} 작업은 시작하지 않았습니다.", f"You did not ask for anything to be worked out, so I started no work ({title}).")


def _start_with(skill: SpecSkill, say: "inquiry._Words") -> str:
    example = starter(skill)
    return say(f"필요하면 ‘{example}’처럼 보내 주세요.", f"To start one, say something like “{example}”.") if example else ""


def asking(text: str, skills: Any) -> List[Any]:
    """The skills whose work `text` names and asks for."""
    return [s for s in settled.owners(skills, text) if opens(text, s)]


__all__ = ["answer", "asking", "opens", "starter"]
