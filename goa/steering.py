"""What a message does to work that is open or was cancelled: stop some of it, give it new values, say how far it is, bring it back.

`answer` comes before anything else reads the message, with or without a model: when the sentence itself says which work is
meant (goa.targets), nobody has to guess. A sentence that says anything besides is left whole to the readers after it."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import earlier, i18n, inquiry, log, negation, notes, numerals, opening, settled, speech, targets
from .correction import REQUEST_ID
from .intake import Message, whole
from .lists import PLAN, ListSkill
from .ontology import ASSUMPTION, CONFIRMED, Claim, State
from .patterns import later, lazy
from .skills import CITIES, TripSkill, UnownedSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer, Task

_log = log.get("steering")

# --- stopping ----------------------------------------------------------------------------------------------------------------
listing = later("listing")
_HALT = lazy(r"(?:취소|중단|중지|스톱|스탑)(?:를|을|시켜)?\s?(?:좀\s?)?(?:부탁(?:해|드려|합니다|드립니다)?|시켜\s?(?:줘|주세요)?|바랍니다|바람|할게|할래|하자|하고|했으면\s?(?:해|좋겠어)|합니다|합시다|하세요|해라|해도\s?(?:돼|됩니다|될\s?것\s?같아)|해(?:\s?(?:줘|주세요|줄래|주실래|주라|줄\s?수\s?있어|주시겠어|주시면\s?(?:돼|됩니다)|둬|버려))?|됐(?:어|다|대|네|습니다)|돼서)?(?:요)?"
             r"|그만(?:\s?(?:해|하자|할게|할래|하고|둬|두자|둘게|둘래|두고|하세요|하셔도\s?돼|하면\s?돼|해도\s?(?:돼|됩니다))(?:\s?(?:줘|주세요|줄래|주실래))?)?(?:요)?"
             r"|멈(?:춰|추)(?:\s?(?:줘|주세요|줄래|주실래|자|세요|고|라|둬|버려))?(?:요)?|(?:관|접)(?:둬|두자|둘래|어|자|을래|을게|고)(?:\s?(?:줘|주세요|둬))?(?:요)?|때려\s?(?:쳐|치자)|없던\s?(?:걸로|일로)(?:\s?(?:해|하자|할게))?(?:\s?(?:줘|주세요))?"
             r"|안\s?(?:해도\s?(?:돼|됩니다|될\s?것\s?같아|괜찮아)|하기로\s?(?:했어|했습니다|함|했어)|하게\s?됐(?:어|습니다)|할래|할게|할\s?거야|가게\s?됐(?:어|습니다)|가기로\s?(?:했어|했습니다|함)|가도\s?(?:돼|됩니다)|갈래|간대|갑니다|가|해)(?:요)?"
             r"|(?:하|가)지\s?(?:마(?:세요)?|말아\s?(?:줘|주세요)|말자|않아도\s?돼|않기로\s?했어)(?:요)?|필요\s?없(?:어|게\s?됐어|어졌어|습니다|을\s?것\s?같아)(?:요)?"
             r"|\b(?:cancel(?:l?ed)?|stop(?:ped)?|abort|drop|scrap|kill|halt|quit|forget(?: about)?|call off|never ?mind|get rid of|(?:i|we) (?:do not|don['’]?t|no longer) (?:need|want)|(?:is|are) (?:off|cancell?ed|not (?:needed|happening)|no longer needed))\b")
_ENOUGH = lazy(r"(?<!다 )됐(?:어|다|고|습니다|네)(?:요)?(?![가-힣])")   # "급여 계산은 됐어": enough of it; "다 됐어" is done
_NO_HALT = lazy(r"(?:취소|중단|중지|스톱)\s?(?:하|시키|되|할|한|했|된)?\s?(?:면|지\s?(?:마|말|않)|려면|려고|려다|까|한|된|했던|했(?:어|니|나|냐|지)|수수료|사유|가능|\s?수\s?(?:있|없))|멈추(?:면|지)|그만(?:두|하)(?:면|지)|안\s?(?:하|가)면|왜|어떻게|언제|뭐|무엇"
                r"|\b(?:don['’]?t|do not|never|without) (?:cancel|stop|abort|drop|scrap|kill|quit)|\b(?:how|what|why|when|if|should|did you)\b|\bnever stop")
_POLITE = lazy(r"줄래|주실래|줄\s?수\s?있|주시겠|될까|\b(?:can|could|would|will) you\b|\bplease\b")
_FILL = lazy(r"(?:거|것|건|걸|꺼|그거|이거|그건|이건|작업|일|요청|건은|그|이|저|좀|그냥|이제|지금|아|음|어|아니|아니다|아냐|네|응|그래|그럼|그리고|근데|그런데|일단|방금|아까|시킨|말한|부탁한|하던|하는|진행|중인|계산|작성|만드는|계획|정리|준비|건들|해|줘|주세요|돼|요|부탁|부탁해|죄송|미안|고마워|감사|다시|만|은|는|을|를|둘|모두|이만|더|이상|안|해도"
             r"|the|a|my|this|that|it|them|those|these|and|or|ok|okay|oh|no|yes|actually|please|now|just|then|so|for|me|us|on|to|with|of|working|doing|task|tasks|work|job|request|requests|any|more|anymore|back|i|we|you|can|could|would|will|let['’]?s|let|thanks|thank|sorry|hey|only|well|calculation|calculating|making|one|ones)", re.IGNORECASE)


def _says_only(rest: str, act: Any, more: Any = None) -> bool:
    """Whether `rest` is an act and small words, nothing else."""
    left = act.sub(" ", rest)
    if more is not None:
        left = more.sub(" ", left)
    return all(_FILL.fullmatch(w) for w in re.findall(r"[^\W_]+(?:['’][a-z]+)?", left))


def _works(tasks: Sequence["Task"], states: Dict[str, State]) -> List[targets.Work]:
    out = []
    own = {t.n: {w.lower() for w in getattr(t.skill, "triggers", ())} for t in tasks}
    for t in tasks:
        state = states.get(t.branch)
        theirs = set().union(*(w for n, w in own.items() if n != t.n)) - own[t.n]   # "견적" names the quote, not the list with an item "견적 합계"
        names = [*(w for w in targets.words_of(t.title) if w not in theirs), *(w.lower() for w in getattr(t.skill, "triggers", ()))]
        if not isinstance(t.skill, UnownedSkill):
            names.append(t.title.lower())
        if isinstance(t.skill, TripSkill):
            city = str(state.get("trip.city").value) if state is not None and state.get("trip.city") is not None else ""
            names = [w for c in CITIES.values() if city in (c["en"], c["ko"]) for w in (*c["names"], *(f"{n} {k}" for n in c["names"] for k in ("출장", "여행", "trip")))] + ["출장", "여행", "trip"]
        called = earlier.name_of(state, t.n) if state is not None else ""
        if called:
            names += [called.lower()]
        out.append(targets.Work(t.n, tuple(dict.fromkeys(names)), t.title))
    return out


def _titles(a: "Agent", tasks: Sequence["Task"]) -> str:
    return i18n.join([a._name(t) for t in tasks], i18n.template_lang(a.lang))


def _which(a: "Agent", text: str, n: int, act: str, among: Sequence["Task"]) -> List["Answer"]:
    """Ask which work is meant. The next message may name it alone."""
    say = inquiry._Words(a.lang)
    names = ", ".join(f"R{t.n} {t.title}" for t in among)
    ask = {"stop": ("어느 작업을 멈출까요?", "Which one should I stop?"), "resume": ("어느 작업을 다시 시작할까요?", "Which one should I bring back?"),
           "progress": ("어느 작업이 궁금하신가요?", "Which one do you mean?")}[act]
    _log.info("req.%d: which work to %s is not said", n, act)
    return notes.tell(a, text, n, "which", say(f"{ask[0]} {names}. " + ("아직 아무것도 멈추지 않았습니다." if act == "stop" else ""),
                                               f"{ask[1]} {names}. " + ("Nothing is stopped yet." if act == "stop" else "")).strip(), Which=act)


def _begin(a: "Agent", text: str) -> int:
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    a._now.decider = "local"   # the sentence itself says it: no model is asked
    _log.info("submit req.%d (%d open): %s", a.n, len(a.open_tasks()), text)
    return a.n


def _halts(rest: str) -> bool:
    if _NO_HALT.search(rest) or re.search(r"[?？]", rest) and not _POLITE.search(rest):
        return False
    return bool((_HALT.search(rest) or _ENOUGH.search(rest)) and _says_only(rest, _HALT, _ENOUGH))


def _stop(a: "Agent", text: str, open_: List["Task"], works: List[targets.Work]) -> Optional[List["Answer"]]:
    if not (_HALT.search(text.lower()) or _ENOUGH.search(text.lower())):
        return None
    if listing.of_item(a, text.lower()):
        return None   # "택시 취소해줘": one item goes, and the list goes on
    after, said = "", targets.read(text, works)
    if said.how == targets.NONE or not _halts(said.rest):
        # "급여는 취소하고 수량은 30개로": one clause stops, and the others are read by themselves
        cut = re.match(r"^(?P<a>[^,.;]{2,60}?(?:취소|중단|그만|멈추)(?:하|두)?고)[\s,]+(?P<b>\S.*)$|^(?P<c>[^.!;]{2,60})[.!;]\s+(?P<d>\S.*)$", text.strip())
        if not cut:
            return None
        said, after = targets.read(cut.group("a") or cut.group("c"), works), cut.group("b") or cut.group("d")
        if said.how not in (targets.NAMED, targets.GROUP) or not _halts(said.rest) or not negation._ACTS.search(after.lower()):
            return None
    by = {t.n: t for t in open_}
    if said.how in (targets.MANY, targets.MISSING) or not said.numbers:
        return _which(a, text, _begin(a, text), "stop", [by[k] for k in said.numbers] or open_)
    n = _begin(a, text)
    out = _halt(a, text, n, [by[k] for k in said.numbers], open_, said.how == targets.EXCEPT)
    return out + (a._read(after) if after else [])


def _halt(a: "Agent", text: str, n: int, gone: Sequence["Task"], open_: Sequence["Task"], tell: bool = False) -> List["Answer"]:
    out: List["Answer"] = []
    left = [t for t in open_ if t not in gone]
    _log.info("req.%d stops %s, %d go on", n, [t.branch for t in gone], len(left))
    for i, t in enumerate(gone):
        if tell and left and i == len(gone) - 1:
            say = inquiry._Words(a.lang)
            a._notices.append(say(f"{_titles(a, left)} 작업은 계속합니다.", f"{_titles(a, left)} {'goes' if len(left) == 1 else 'go'} on."))
        out += a._apply("k4", 1.0, text, n, t)
    return out


_JUST = lazy(r"(?:방금|아까|좀\s?전에?)?\s?(?:말한|넣은|바꾼|준|적용한|추가한)|(?:적용|반영|변경|정정)|\b(?:just|i|that|said|added|gave|applied|earlier)\b")


def _value_back(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """"할인은 취소해줘": a value that was changed goes back to what it was, and the work goes on."""
    t = text.lower()
    if not _HALT.search(t) or _NO_HALT.search(t) or re.search(r"[?？\d]", t):
        return None
    names = sorted({x.lower() for j in a._jobs() for i in getattr(j.skill, "inputs", ()) for x in [*j.skill.names(i["id"]), *j.skill.called(i["id"])] if len(x) > 1}, key=len, reverse=True)
    for name in names:
        span = settled._at(name, t)
        if span is None:
            continue
        rest = re.sub(r"^(?:은|는|이|가|을|를|도|만)(?![가-힣])", "", t[span[1]:])
        if not _says_only(t[:span[0]] + " " + rest, _HALT, _JUST):
            return None
        # "할인" is said for "할인율": the name of what was changed is what the history knows
        full = next((x for j in a._jobs() for i in getattr(j.skill, "inputs", ()) if name in {y.lower() for y in [*j.skill.names(i["id"]), *j.skill.called(i["id"])]} for x in j.skill.names(i["id"])), name)
        last = inquiry.last_correction(full, a.repo, [(x.branch, x.base, x.skill) for x in a.open_tasks()], a.skills)
        if last is None:
            return None
        return a._undo(Message(full, whole(text), getattr(text, "redacted", False)), _begin(a, text))
    return None


# --- how far it is ---------------------------------------------------------------------------------------------------------------
_FAR = lazy(r"어디\s?(?:까지|쯤)(?:\s?(?:됐|했|왔|진행|하고|된|갔|되)[가-힣]*)?(?:\s?있[가-힣]*)?|(?:언제|몇\s?시(?:에|쯤)?)(?:쯤|까지)?\s?(?:끝|다\s?(?:돼|되|끝)|완료|마무리)[가-힣]*|얼마나\s?(?:남았|남은|걸|됐|진행|더)[가-힣]*(?:\s?(?:걸|남)[가-힣]*)?|(?:다|거의)\s?(?:됐|돼|되|끝|했|완료)[가-힣]*|끝났[가-힣]*|완료\s?됐[가-힣]*|(?:뭐|뭘|무엇을?|무슨\s?(?:일|작업)(?:을)?|어떤\s?(?:일|작업)(?:을)?)\s?(?:하고\s?있|하는\s?(?:중|거)|해|하니|하는데|진행)[가-힣]*"
            r"|진행\s?(?:상황|상태|률|도|정도)?(?:은|는|이|가|을|를)?(?:\s?(?:어때|어떻게|알려|보여|어떤|됐|되고|돼|중)[가-힣]*)?|진척(?:도|률|상황)?|(?:작업\s?)?상황|잘\s?(?:돼|되|진행)[가-힣]*(?:\s?있[가-힣]*)?|어떻게\s?(?:돼|되)[가-힣]*(?:\s?(?:가|있)[가-힣]*)?|몇\s?(?:단계|프로|퍼센트|%)[가-힣]*(?:\s?(?:됐|왔|남|끝)[가-힣]*)?"
            r"|\b(?:how far(?: along)?|how (?:much |long )?(?:longer|more time)|how (?:much|long)(?: is| more)*(?: left| to go| will .{0,12} take)|how long|(?:progress|status)(?: update)?|(?:done|finished|ready)(?: yet)?|(?:what|which)(?:['’]?s| is| are)(?: you)?(?: currently| now)? (?:working on|doing|running|in progress|open)|when will|any updates?|where (?:are we|are you|is it|do (?:we|things) stand)|how(?:['’]?s| is| are)(?: it| things| everything)? (?:going|coming along|doing))\b")
_FAR_FILL = lazy(r"알려(?:\s?(?:줘|주세요|줄래))?|말해(?:\s?(?:줘|주세요))?|보여(?:\s?(?:줘|주세요))?|있(?:어|나|니|는지|어요|습니까)|어때(?:요)?|각각|현재|한\s?번|확인(?:해)?|돼가|되나요?|업데이트|나와|끝나[가-힣]*|\b(?:is|are|be|tell|show|give|what['’]?s|what|where|how|when|will|s|going|yet|right|currently|everything|all|do|does|did|finish|end|take|left|remaining|along|get|let|know|check|by|in|at|coming)\b")
_GO_ON = lazy(r"(?:계속|이어서|마저)\s?(?:해|하자|진행|해라|하세요|부탁|가자|해줘)[가-힣\s]*|(?:계속|이어서)$|\b(?:continue|go on|carry on|keep going|keep working|proceed)\b")
_IS_ASKED = lazy(r"[?？]|어디|언제|얼마|뭐|뭘|무슨|어떻게|어때|몇|알려|보여|상황|진척|진행|\b(?:how|what|when|where|which|status|progress|updates?|done|finished|ready)\b")


def _line(a: "Agent", t: "Task", state: State) -> str:
    """How far one piece of work is, in a line."""
    say, facts = inquiry._Words(a.lang), a._status_facts(t, state)
    done, left = [x[0] for x in facts["found"]] + [x[0] for x in facts["decided"]], facts["working_on"]
    if facts["refused"]:
        return say(f"{t.title}: 답을 기다리고 있습니다. {' '.join(facts['refused'])}", f"{t.title}: waiting for you. {' '.join(facts['refused'])}")
    if not left:
        return say(f"{t.title}: 마무리하고 있습니다.", f"{t.title}: finishing up.")
    left = [x for x in left if x not in done]
    total = len(done) + len(left)
    return say(f"{t.title}: {total}단계 중 {len(done)}단계를 마쳤습니다. 다음은 {left[0]}입니다.", f"{t.title}: {len(done)} of {total} steps done, {left[0]} next.")


def _far(a: "Agent", text: str, open_: List["Task"], works: List[targets.Work], states: Dict[str, State]) -> Optional[List["Answer"]]:
    t = text.lower().strip()
    on = _GO_ON.search(t)
    if not on and not (_FAR.search(t) and _IS_ASKED.search(t)):
        return None
    said = targets.read(text if on else _FAR.sub(" , ", t), works)   # "다 됐어?" says how far, not which
    if not _says_only(said.rest, _GO_ON if on else _FAR, _GO_ON if on else _FAR_FILL) or re.search(r"\d", said.rest):
        return None
    if said.how == targets.MISSING:
        return _which(a, text, _begin(a, text), "progress", open_)
    by = {x.n: x for x in open_}
    about = [by[k] for k in said.numbers] if said.how not in (targets.NONE,) else list(open_)
    if on and said.how == targets.EXCEPT:   # "급여는 취소하지 말고 계속해"
        about = list(open_)
    if any(isinstance(x.skill, ListSkill) and x.skill.kind == PLAN for x in about) and re.search(r"언제|\bwhen\b", t):
        return None   # the end of a schedule is a date of it
    say, n = inquiry._Words(a.lang), _begin(a, text)
    if len(open_) == 1 and not on:   # one piece of work says more of itself (see Agent._status_facts)
        return a._apply("k5", 1.0, text, n, about[0])
    lines = [_line(a, x, states[x.branch]) for x in about]
    head = say("계속하고 있습니다. ", "Still on it. ") if on else ""
    _log.info("req.%d asks how far %s is", n, [x.branch for x in about])
    a._incoming = None
    ref = about[-1].branch
    return [a._record_answer("interim", head + ("\n".join(f"- {x}" for x in lines) if len(lines) > 1 else lines[0]) if not (head and len(lines) > 1) else head + "\n" + "\n".join(f"- {x}" for x in lines),
                             f"req.{n}", "k5", 1.0, ref, a.repo.rev(ref) or "", user_text=text)]


# --- taking a stop back --------------------------------------------------------------------------------------------------------
_BACK = lazy(r"(?:되|다시\s?)?살려(?:\s?(?:내|줘|주세요|줄래|둬|보자))*|(?:다시\s?)?(?:재개|복구|복원)(?:해|하자|할게|시켜)?(?:\s?(?:줘|주세요|줄래))?|취소\s?(?:한|했던|된)?\s?(?:거|것|건|작업|일)?(?:를|을)?\s?(?:취소|철회|되돌려|되돌리|물러|없던\s?(?:걸로|일로))(?:해|자|하자)?(?:\s?(?:줘|주세요|줄래))?|(?:취소|중단|멈춘|멈췄던)(?:한|했던|된)?\s?(?:거|것|건|작업|일)?(?:를|을)?\s?다시\s?(?:해|시작|진행|열어)[가-힣]*(?:\s?(?:줘|주세요|줄래))?"
             r"|\b(?:resume|restore|un-?cancel|reopen|revive|bring back|bring|undo the (?:cancel\w*|stop))\b(?:\s+back)?")
_AGAIN = lazy(r"다시\s?(?:해|하자|할래|할게|시작|진행|이어|열어|계속|돌려)(?:[가-힣]{0,3})(?:\s?(?:줘|주세요|줄래|주실래))?|(?:취소|중단)하지\s?(?:마|말아)[가-힣]*(?:\s?줘)?|(?:계속|이어서|마저)\s?(?:해|하자|진행)[가-힣]*(?:\s?(?:줘|주세요|줄래))?|(?:되돌려|돌려놔|원래대로)(?:\s?(?:놔|줘|주세요|해))*|\b(?:continue|go on|carry on|keep going|start (?:it )?again|undo(?: that)?|restart|don['’]?t (?:cancel|stop))\b(?:\s+(?:it|that))?")
_THE_STOPPED = lazy(r"(?:취소|중단|정지)(?:한|했던|된|됐던)|멈춘|멈췄던|그만둔|그만뒀던|\b(?:what (?:you|i|we) (?:just )?)?(?:cancell?ed|stopped)\b", re.IGNORECASE)   # names the work that was stopped, whichever it is
_STOPPED = lazy(r"(?:뭐|뭘|무엇을?|어떤\s?(?:거|것|작업|일)(?:을|를)?|취소\s?(?:한|된|했던)\s?(?:거|것|작업|일|요청)?(?:은|는|이|가)?).{0,12}(?:취소|중단|멈췄|뭐|무엇|있|보여|알려|목록)|취소\s?(?:목록|내역)|\b(?:what|which)\b.{0,24}\b(?:cancel|stop|drop)", re.IGNORECASE)


class Gone(NamedTuple):
    n: int
    title: str
    work: targets.Work
    by: str          # the request that stopped it, as last said


def _gone(a: "Agent") -> List[Gone]:
    """The cancelled work, the one stopped last first."""
    numbers = {int(b.rsplit("/", 1)[1]) for b in a.repo.branches("cancelled/req/") if b.rsplit("/", 1)[1].isdigit()} - {t.n for t in a.open_tasks()}
    if not numbers:
        return []
    order: List[Tuple[int, str]] = []
    try:
        for _, body in a.repo.log("answers", n=200):
            tr = inquiry.trailers(body)
            m = re.match(r"cancelled/req/(\d+)@", tr.get("Source", ""))
            if m and tr.get("Relation", "").startswith("k4") and int(m.group(1)) in numbers and int(m.group(1)) not in {x for x, _ in order}:
                order.append((int(m.group(1)), tr.get("Request", "")))
    except RuntimeError:
        pass
    out = []
    for k, by in order:   # one that failed to start was never stopped by anybody
        state = a.repo.read_state(f"cancelled/req/{k}")
        said = state.get(f"req.{k}")
        text = str(said.value or "") if said is not None else ""
        skill = a._route(text)
        names = [*targets.words_of(said.label if said is not None else ""), *(w.lower() for w in getattr(skill, "triggers", ())), earlier.name_of(state, k).lower()]
        if isinstance(skill, TripSkill):
            names += ["출장", "여행", "trip"] + [w for c in CITIES.values() if state.get("trip.city") is not None and state.get("trip.city").value in (c["en"], c["ko"]) for w in c["names"]]
        out.append(Gone(k, said.label if said is not None and said.label else text[:40], targets.Work(k, tuple(w for w in names if w), ""), by))
    return out


def _back(a: "Agent", text: str) -> Optional[List["Answer"]]:
    t = text.lower()
    lists_, strong, weak = _STOPPED.search(t), _BACK.search(t), _AGAIN.search(t)
    if not (lists_ or strong or weak) or re.search(r"\d", targets._SPOT.sub(" ", t)):
        return None
    gone = _gone(a)
    there = _still(a, text, t, gone) if strong and not re.search(r"[?？]", t) else None
    if there is not None or not gone:
        return there
    say = inquiry._Words(a.lang)
    by = {g.n: g for g in gone}
    if lists_ and not strong and (re.search(r"[?？]", t) or re.search(r"알려|보여|목록|내역", t)):
        if not _says_only(targets.read(text, [g.work for g in gone]).rest, _STOPPED, lazy(r"취소[가-힣]*|뭐[가-힣]*|했[가-힣]*|알려|보여|있[가-힣]*|목록|내역|전부|did|have|has|been|\w*cancel\w*|stop\w*|what|which|so far")):
            return None
        n, titles = _begin(a, text), i18n.join([g.title for g in reversed(gone)], "ko" if say.ko else "en")
        return notes.tell(a, text, n, "cancelled", say(f"취소한 작업은 {titles}입니다. ‘{gone[0].title} 다시 살려줘’라고 하시면 이어서 합니다.",
                                                       f"Cancelled: {titles}. Say “bring the {gone[0].title} back” and I'll carry on with it."))
    last = notes.last(a).get("Relation", "").startswith("k4")
    works = sorted((g.work for g in gone), key=lambda w: w.n)
    said = targets.read(text, works)
    if not _says_only(_THE_STOPPED.sub(" ", _BACK.sub(" ", said.rest)), _AGAIN) or re.search(r"[?？]", t) and not _POLITE.search(t):
        return None
    if said.how in (targets.NONE, targets.MANY) and not said.numbers:
        if not strong and not last and not _THE_STOPPED.search(t):
            return None   # "다시 해줘" with nothing just stopped is about something else
        pick = [g for g in gone if g.by == gone[0].by]   # all that one message stopped
    elif said.how == targets.MISSING:
        return _which(a, text, _begin(a, text), "resume", [_Named(g) for g in gone])  # type: ignore[misc]
    elif said.how == targets.MANY and not re.search(r"둘|모두|전부|다 |both|all", t):
        pick = [by[k] for k in said.numbers][-1:] if len({by[k].title for k in said.numbers}) == 1 else []
        if not pick:
            return _which(a, text, _begin(a, text), "resume", [_Named(by[k]) for k in said.numbers])  # type: ignore[misc]
    else:
        pick = [by[k] for k in said.numbers]
    return _revive(a, text, _begin(a, text), sorted(pick, key=lambda g: g.n))


def _still(a: "Agent", text: str, t: str, gone: Sequence[Gone]) -> Optional[List["Answer"]]:
    """"급여 다시 살려줘" of work that is done, or that runs: no stop took it away, so there is nothing to bring back and no
    second one is begun."""
    jobs = [j for j in a._jobs() if j.skill.settled and "@" not in j.skill.name]
    works = [targets.Work(-k, tuple(dict.fromkeys([*targets.words_of(j.skill.title_on("", j.state)), *(w.lower() for w in getattr(j.skill, "triggers", ()))])), "") for k, j in enumerate(jobs, 1)]
    said = targets.read(text, works)
    if not jobs or not _says_only(said.rest, _BACK, _AGAIN):
        return None
    named = [jobs[-k - 1] for k in said.numbers] if said.how == targets.NAMED else []
    if named and gone and targets.read(text, [g.work for g in gone]).how in (targets.NAMED, targets.MANY):
        return None   # one of that name was stopped
    if not named and (said.how not in (targets.NONE, targets.GROUP) or gone or notes.last(a).get("Inquiry") != "stop" and not re.search(r"살려|\b(?:bring|revive|un-?cancel)", t)):
        return None
    say, n = inquiry._Words(a.lang), _begin(a, text)
    rows = []
    for j in (named or jobs)[:3]:
        title, view = j.skill.title_on("", j.state), inquiry.done(j)
        got = [say.named(j.skill, view, c, view.get(c).value) for c in j.skill.produces if view.get(c) is not None and view.get(c).status == CONFIRMED and inquiry._number(view.get(c).value)][-2:]
        rows.append(say(f"{i18n.josa(title, '은/는')} 취소되지 않고 그대로 있습니다: {', '.join(got)}.", f"The {title} was never cancelled and is still there: {', '.join(got)}."))
    _log.info("req.%d brings back work that is there: nothing is begun", n)
    a._incoming = None
    return notes.tell(a, text, n, "there", " ".join(rows), (named or jobs)[0].ref)


class _Named:
    def __init__(self, g: Gone):
        self.n, self.title = g.n, g.title


def _revive(a: "Agent", text: str, n: int, pick: Sequence[Gone]) -> List["Answer"]:
    say, back = inquiry._Words(a.lang), [a.restore_task(str(g.n)) for g in pick]
    a._relink()
    _log.info("req.%d brings back %s", n, [t.branch for t in back])
    lines = [_line(a, t, a.repo.read_state(t.branch)) for t in back]
    a._incoming = None
    return [a._record_answer("interim", say(f"{_titles(a, back)} 작업을 다시 이어서 합니다. ", f"Carrying on with {_titles(a, back)}. ") + " ".join(lines), f"req.{n}", "", 1.0,
                             back[-1].branch, a.repo.rev(back[-1].branch) or "", user_text=text, extra={"Restores": ", ".join(t.branch for t in back)})]


# --- a new value, said while several pieces of work are open --------------------------------------------------------------------
_PIECE = lazy(r",(?!\d) ?|; ?|[.!](?= |$)|(?<=[가-힣])(?:하고|이고|고)(?:요)? | (?:그리고|및) | (?:and(?: also)?|then) ", re.IGNORECASE)   # of a text with single blanks
_MONEY = lazy(r"[₩$]|\d\s?(?:원|won\b|krw\b|만|천|억)|%|퍼센트|percent", re.IGNORECASE)
_A_VALUE = lazy(r"^(?:[가-힣]{2,8}(?:은|는|을|를)?\s?)?[₩$]?\d[\d,.]*\s?[가-힣%]{0,4}\s?(?:이하|이내|이상|미만)?(?:으로|로)(?:\s?(?:해|바꿔|변경해|수정해|맞춰|잡아)\s?(?:줘|주세요|요)?)?\W*$|^(?:the |a |my )?(?:[a-z]+ ){0,3}(?:is |to |at |under |within |of ){1,2}[₩$]?\d[\d,.]*\s?[a-z]{0,8}\W*$", re.IGNORECASE)
_FRONT = lazy(r"^\W*(?:(?:아|음|어|네|응|그럼|그러면|근데|그런데|그리고|아니|아니다|아냐|참|oh|ok|okay|and|also|so|then|actually|please)[\s,]+)+", re.IGNORECASE)


_SUBJECT = lazy(r"(?<![가-힣])(?!(?:이제|그건|이건|그거|이거|그|이)(?:은|는|이|가)?\s)[가-힣]{2,8}(?:은|는|이|가|을|를)\s?[₩$]?\d|\b(?:the|my|our)\s+[a-z]{3,}(?:\s[a-z]+)?\s+(?:to|is|at|of)\s+[₩$]?\d|\b(?:budget|salary|rent)\b")


class Part(NamedTuple):
    text: str
    owners: List["Task"]
    kinds: Set[str]


def _claims(t: "Task", piece: str, state: State) -> Tuple[int, List[Claim]]:
    """(how sure the values of `piece` are of this work, the claims): 3 its own name for one is said, 2 only it counts in
    that unit, 1 an amount of money or a percentage with no name, 0 none."""
    if not t.skill.settled:
        return 0, []
    low = piece.lower()
    got = [c for c in t.skill.interpret(piece, "probe", state, 0) if c.value is not None]
    if not got:
        return (3 if t.skill.refused(piece, state) and any(settled._at(n.lower(), low) for c in state for n in t.skill.names(c.id) if len(n) > 1) else 0), []
    names = [n.lower() for c in got for n in [*t.skill.names(c.id), *t.skill.called(c.id)]]
    if any(settled._at(n, low) for n in names) or any(c.id.startswith("constraint.") and c.id != "constraint.budget" for c in got) or any(c.id == "trip.city" for c in got):
        return 3, got
    if not _MONEY.search(piece):
        return 2, got
    # "예산은 50만원 이하로" of work that has no budget: the amount has a name, and it is none of this work's
    return (0, []) if _SUBJECT.search(low) else (1, got)


def _pieces(text: str) -> List[str]:
    out: List[str] = []
    for part in _PIECE.split(" ".join(text.split())):
        part = part.strip()
        if not part:
            continue
        if out and not re.search(r"\d|박|층", out[-1]):   # "견적은, 단가 만원으로": the name goes with what it is said of
            out[-1] = f"{out[-1]} {part}"
        else:
            out.append(part)
    return out


def _correct(a: "Agent", text: str, open_: List["Task"], works: List[targets.Work], states: Dict[str, State]) -> Optional[List["Answer"]]:
    t = _FRONT.sub("", numerals.plain(str(text)))
    low = t.lower()
    if len(open_) < 2 or len(t) > targets.MAX_CHARS or not re.search(r"\d|박|층", t):
        return None
    if inquiry._asks(low) and not speech.ORDER.search(low) or speech.supposes(low) or speech.judge(t).kind or inquiry.undo_asked(t) or negation.read(t).kind:
        return None
    busy = {x.skill.name for x in open_}
    own = settled.owners(a.skills, t)
    if any(settled.another(t, s) for s in own) or opening._COLON.match(t):
        return None
    if [s for s in own if s.name not in busy] and not settled.sets_input(t, [(x.skill, states[x.branch]) for x in open_]):
        return None   # work of its own
    if re.search(REQUEST_ID, low):
        return None   # a request number has its own reader, which also checks what else the sentence names
    by, parts = {x.n: x for x in open_}, []
    for piece in _pieces(t):
        said = targets.read(piece, works)
        found = [(sure, x) for x in open_ for sure, _ in [_claims(x, piece, states[x.branch])] if sure]
        if any(getattr(x.skill, "percent_doubt", lambda *_: None)(piece, states[x.branch]) is not None for _, x in found):
            return None
        meant = [by[k] for k in said.numbers] if said.how == targets.NAMED else []
        if meant:
            use = piece if not targets._SPOT.search(piece.lower()) and any(x in meant for _, x in found) else said.rest
            hold = [x for x in meant if _claims(x, use, states[x.branch])[0]]
            # "월급을 300만원으로": the name of one is an input of another as well
            both = [x for sure, x in found if sure == 3 and x not in meant and not hold]
            if hold or both:
                parts.append(Part(use if hold else piece, hold or both, {"named"}))
                continue
            return None
        best = max((sure for sure, _ in found), default=0)
        others = [x for x in open_ if not x.skill.settled]
        if not best and len(others) == 1 and a.shares and _A_VALUE.match(piece):
            parts.append(Part(piece, others, {"named"}))   # "예산은 50만원 이하로": GOA's own work has no such value
            continue
        who = [x for sure, x in found if sure == best]
        if not who:
            if parts and not re.search(r"\d", piece) and _says_only(piece, settled.CHANGE, lazy(r"해\s?(?:줘|주세요)|부탁[가-힣]*|바꿔[가-힣]*|변경[가-힣]*|수정[가-힣]*|둘|다|모두")):
                continue
            return None
        parts.append(Part(piece, who, set()))
    if not parts:
        return None
    sure = [p for p in parts if len(p.owners) == 1 or "named" in p.kinds]
    open_question = [p for p in parts if p not in sure]
    n, out = _begin(a, text), []
    for x in open_:
        mine = [p.text for p in sure if x in p.owners]
        if mine:
            said_ = Message(", ".join(mine), whole(text), getattr(text, "redacted", False))
            got = _claims(x, str(said_), states[x.branch])[1]
            rel = "k2" if any(c.type == ASSUMPTION for c in got) or not got else "k1"
            _log.info("req.%d: %r goes to %s", n, str(said_), x.branch)
            out += a._apply(rel, 1.0, said_, n, x, probed=got)
    for p in open_question[:1]:
        k = n if not out else _begin(a, p.text)
        _log.info("req.%d: %d pieces of work can take %r", k, len(p.owners), p.text)
        out += a._ask_target({"n": k, "text": p.text, "target": None, "rel": "k2", "confidence": 1.0, "candidates": {str(x.n): [x.title, x.text] for x in open_ if x in p.owners or isinstance(x.skill, UnownedSkill)}})
    return out


_RATHER = lazy(r"^\W*(?:아니다|아니야|아냐|아니|잠깐만?|no|actually|wait|sorry)[\s,.]+(?:그냥\s*|다시\s*|just\s*|make it\s*|keep it (?:at )?)?(?P<n>[₩$]?\d[\d,.]*\s?(?:천만|백만|십만|만|천|억)?)\s?(?P<unit>[가-힣%]{0,3}|won|units?|%)\s?(?:으로|로)?\s*(?:그대로|유지|다시|해\s?줘|할게|하자|해)*(?:\s*(?:둬|가자|해\s?줘|하자|할게))?\W*$", re.IGNORECASE)


def _rather(a: "Agent", text: str, open_: List["Task"]) -> Optional[List["Answer"]]:
    """"아니다 300만원 그대로" right after a correction: another value for what was just changed."""
    m = _RATHER.match(numerals.plain(str(text)))
    if not m or not open_:
        return None
    last = inquiry.last_correction("", a.repo, [(t.branch, t.base, t.skill) for t in open_], a.skills)
    task = next((t for t in open_ if last is not None and t.branch == last.branch), None)
    if task is None or last is None or f"req.{a.n}" != last.request:
        return None
    ids = [cid for cid, c in last.before if c is None or type(c.value) in (int, float)]
    label = next((x for x in (task.skill.names(ids[0]) if len(ids) == 1 else ())), "")
    if not label:
        return None
    said = Message(f"{label} {m.group('n')}{m.group('unit')}", whole(text), getattr(text, "redacted", False))
    got = [c for c in task.skill.interpret(str(said), "probe", a.repo.read_state(task.branch), 0) if c.id == ids[0]]
    return a._apply("k2", 1.0, said, _begin(a, text), task, probed=got) if got else None


# --- all of it -----------------------------------------------------------------------------------------------------------------
def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """What `text` does to the work there is; None when it is about something else."""
    if a.pending or len(text) > targets.MAX_CHARS or "\n" in text.strip():
        return None
    open_ = a.open_tasks()
    asked = notes.last(a).get("Which", "")
    if asked:
        got = _reply(a, text, asked, open_)
        if got is not None:
            return got
    if open_:
        states = {t.branch: a.repo.read_state(t.branch) for t in open_}
        works = _works(open_, states)
        got = _stop(a, text, open_, works) or _far(a, text, open_, works, states) or _rather(a, text, open_) or _correct(a, text, open_, works, states)
        if got is not None:
            return got
    return _back(a, text) or _value_back(a, text)


def _reply(a: "Agent", text: str, asked: str, open_: List["Task"]) -> Optional[List["Answer"]]:
    """The reply to `_which`: a name, a number or "둘 다", with nothing else said."""
    gone = _gone(a) if asked == "resume" else []
    works = sorted((g.work for g in gone), key=lambda w: w.n) if gone else _works(open_, {t.branch: a.repo.read_state(t.branch) for t in open_})
    said = targets.read(text, works)
    if said.how not in (targets.NAMED, targets.GROUP, targets.EXCEPT) or not said.numbers or not _says_only(said.rest, _HALT if asked == "stop" else _BACK):
        return None
    n = _begin(a, text)
    if asked == "resume":
        return _revive(a, text, n, [g for g in sorted(gone, key=lambda g: g.n) if g.n in said.numbers])
    pick = [t for t in open_ if t.n in said.numbers]
    if asked == "stop":
        return _halt(a, text, n, pick, open_)
    a._incoming = None
    return [a._record_answer("interim", "\n".join(_line(a, t, a.repo.read_state(t.branch)) for t in pick), f"req.{n}", "k5", 1.0, pick[-1].branch, a.repo.rev(pick[-1].branch) or "", user_text=text)]


__all__ = ["answer"]
