"""Questions that doubt or check a result, turn it round, or ask for several cases at once.

    330000원 맞아? / 100만원 넘어? / 총액 틀린 것 같은데?     compared with, or worked out again from, what is stored
    예산 50만원인데 몇 개 살 수 있어? / 할인 몇 % 해야 100만원 돼?   the input that gives a result
    할인 5%랑 10% 중 뭐가 나아? / 수량 10부터 50까지 10개 단위로      several cases beside one another
    견적 총액이랑 실수령액 알려줘                               several values at once

The values are computed in memory (goa.inquiry) and nothing is stored. `goa.worded` marks the names and numbers, and a question
is answered only when a pattern matches the whole of it."""
from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, limits, lists, log, notes, offers, onward, worded
from .ontology import DECISION, Claim, State
from .patterns import lazy
from .specskill import SpecSkill
from .worded import FIELD, ITEM, JOB, NUM, RESULT, TIMES

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("confirm")
MAX_CASES = 12
MAX_COUNT = 10 ** 9

_ABOUT = rf"(?:(?:그럼|그러면|혹시|지금|이거|이건|그거|그러니까|아니|근데|잠깐)[\s,]*){{0,4}}(?:(?P<job>{JOB})(?:서)?(?:의|은|는)?\s*)?(?:(?P<result>{RESULT})(?:이|가|은|는|을|를|의)?\s*)?"
_ENDS = r"[\s?？.!~]*$"
_TELLS = r"(?:알려|보여|말해|계산해|뽑아|정리해|비교해)\s?(?:줘요?|주세요|줄래\??|봐)?"
_ASKS = rf"(?:얼마(?:야|예요|인가요?|죠|지|에요|씩이야|나 ?돼)?|{_TELLS}|뭐야|어떻게 ?(?:돼|되나요?|달라져?))"
_TOP = lazy(rf"^[\s'‘“(]*{_ABOUT}(?P<n>{NUM})(?:이|가)?\s*(?:맞(?:아요?|지요?|죠|나요?|는 ?(?:거|건)(?:야|지|가)?|습니까)|아니(?:야|에요|지|죠|었어|었나|ㄴ가)|아닌(?:가요?|지)|이지|이죠|였지|였나|이야){_ENDS}"
            rf"|^[\s'‘“(]*(?:is )?(?:the |my )?(?:(?P<job2>{JOB}) )?(?:(?P<result2>{RESULT}) )?(?:is )?(?:it )?(?P<n2>{NUM}) (?:right|correct|the right (?:number|amount|total)){_ENDS}")
_OVER = lazy(rf"^[\s'‘“(]*(?:(?:(?P<item>{ITEM})(?:의)?\s*)?(?P<field>{FIELD})(?:이|가|을|를|은|는)?\s*(?P<to>{NUM})(?:으로|로)?\s*(?:하면|바꾸면|늘리면|줄이면|이면|면|올리면|내리면)\s*)?{_ABOUT}(?P<n>{NUM})(?:을|를|은|는|보다|도)?\s*"
             rf"(?P<how>안 ?넘|넘|초과|이상|이하|미만|커|많|작|적|비싸|싸)(?:어요?|나요?|지요?|죠|는 ?거야|니|겠지|을까요?|이야|인가요?|아요?|습니까)?{_ENDS}"
             rf"|^[\s'‘“(]*(?:is (?:it|the (?P<result2>{RESULT})) )(?P<how2>over|above|more than|under|below|less than) (?P<n2>{NUM}){_ENDS}")
_B, _C = (_ABOUT.replace("?P<job>", f"?P<job{k}>").replace("?P<result>", f"?P<result{k}>") for k in (2, 3))
_DOUBT = lazy(rf"^[\s'‘“(]*{_ABOUT}(?:계산(?:이|을|은)?\s*)?(?:좀\s*|뭔가\s*|어딘가\s*)*(?:틀린|틀렸|잘못(?:된| ?계산(?:된|한))?|이상한|이상해|안 ?맞는)\s*(?:거|것)?\s*(?:같(?:은데요?|아요?|네요?)|아니(?:야|에요|지)|아닌가요?|어요?|거야|는데)?{_ENDS}"
              rf"|^[\s'‘“(]*{_B}(?:계산\s*)?(?:다시|한 ?번 ?더)\s*(?:한 ?번\s*)?(?:계산|검산|확인)?\s*(?:해)\s*(?:봐|줘|주세요|볼래|보자){_ENDS}"
              rf"|^[\s'‘“(]*{_C}(?:제대로|맞게|정확히|정확하게|올바르게)\s*(?:계산|나온|한|된)\s*(?:한|된|했|됐)?\s*(?:거|것|게|건)?\s*(?:야|맞아|맞지|어|지|나요?|가요?|인가요?|맞나요?)*{_ENDS}"
              rf"|^[\s'‘“(]*(?:that|this|the|your) (?:(?:{JOB}|{RESULT}|number|amount|sum|math|calculation) )?(?:looks|seems|is|must be|can['’]t be) (?:wrong|off|right|incorrect|a bit off|too (?:high|low)){_ENDS}"
              rf"|^[\s'‘“(]*(?:are you sure(?: about (?:that|this|it))?|(?:double[- ]?check|recheck|check) (?:that|this|it|the (?:math|{RESULT}))|did you (?:get|calculate|work) (?:that|it|this)(?: out)? right|do the math again){_ENDS}")
_HOW_MANY = lazy(rf"^[\s'‘“(]*(?:(?:예산|돈|총 ?예산)(?:이|은|는)?\s*)?(?P<n>{NUM})(?:이|으로|로|원으로|어치)?\s*(?:인데|이면|면|있으면|있는데|안에서|이내로|이내면|까지(?:면)?|한도로|한도면|로는|가지고|갖고)?\s*,?\s*(?:최대(?:한)?\s*)?(?:(?P<item>{ITEM})(?:은|는|을|를)?\s*)?"
                 rf"(?:최대(?:한)?\s*)?몇\s*(?:개|대|명|장|권|병|박스|세트)(?:까지|나)?\s*(?:살|구매|주문|가능|돼|되|할|만들|야|이야|예요|인가)[가-힣 ]{{0,10}}{_ENDS}"
                 rf"|^[\s'‘“(]*(?:최대\s*)?몇\s*(?:개|대|명|장|권|병|박스|세트)(?:까지)?\s*(?:하면|사면|주문하면|해야|까지)?\s*{_ABOUT}(?P<n2>{NUM})(?:을|를|이|은|는)?\s*(?:안\s?넘|이하|이내|넘지|안쪽|아래|안에)[가-힣 ]{{0,12}}{_ENDS}"
                 rf"|^[\s'‘“(]*(?:how many|what (?:quantity|number))(?: (?:units|(?P<item2>{ITEM})))? (?:can|could|may) (?:i|we) (?:buy|get|afford|order) (?:with|for|on) (?:a (?:budget|total) of )?(?P<n3>{NUM}){_ENDS}")
_REACH = lazy(rf"^[\s'‘“(]*(?:(?P<item>{ITEM})(?:의)?\s*)?(?P<field>{FIELD})(?:이|가|을|를|은|는)?\s*(?:얼마(?:나|를|로)?|몇\s*(?:개|대|명|%|퍼센트|프로|원)?(?:를|을|로)?)\s*(?:까지\s*)?(?:돼야|되어야|해야|이어야|여야|하면|이면|깎아야|올려야|올리면|깎으면|내야|있어야|팔아야)\s*{_ABOUT}(?P<n>{NUM})(?:이|가|으로|로|을|를)?\s*(?:돼|되|나와|나오|맞|넘|달성|이야|가능)[가-힣 ]{{0,6}}{_ENDS}"
              rf"|^[\s'‘“(]*what (?P<field2>{FIELD}) (?:do i need|would|makes?|gives?|gets?)(?: for| make| give| get)?(?: me| it)?(?: to)?(?: (?:the|a) (?:{RESULT}(?: of)?))?(?: to)?(?: be)? ?(?P<n2>{NUM}){_ENDS}")
_VERSUS = lazy(rf"^[\s'‘“(]*(?:(?P<item>{ITEM})(?:의)?\s*)?(?P<field>{FIELD})(?:을|를|은|는|이|가)?\s*(?P<ns>{NUM}(?:\s*(?:,|이?랑|하고|과|와|또는|vs\.?|아니면|or|and)\s*{NUM}){{1,5}})(?:로|으로)?\s*(?:하면)?\s*(?:중에?서?|비교|각각|일 ?때|면|이면|,)?\s*"
               rf"(?:뭐가|어느 ?(?:게|쪽이?|것이)|어떤 ?게|각각)?\s*(?:더\s*)?(?:나아|낫|좋|싸|저렴|유리|이득|비교|총액|합계|{RESULT}|얼마|어떻게)[가-힣은는이가을를 ]{{0,10}}{_ENDS}"
               rf"|^[\s'‘“(]*(?:which is (?:better|cheaper),? |compare )(?:a )?(?P<field2>{FIELD})(?: of)? (?P<ns2>{NUM}(?:,? (?:or|and|vs\.?) {NUM}){{1,4}}){_ENDS}")
_SPAN = lazy(rf"^[\s'‘“(]*(?:(?P<item>{ITEM})(?:의|이|을|를)?\s*)?(?:(?P<field>{FIELD})(?:을|를|은|는|이|가)?\s*)?(?P<a>{NUM}|\d+)\s*(?:부터|에서|[~∼〜～-])\s*(?P<b>{NUM})(?:까지)?(?:를|을)?\s*(?:(?P<step>{NUM})(?:씩)?\s*(?:간격|단위|씩)?(?:으로|로|마다)?\s*)?"
             rf"(?:일\s?때|이면|하면|면|으로|로)?\s*(?:각각\s*)?(?:{_ABOUT})(?:각각\s*)?(?:표로\s*)?{_ASKS}{_ENDS}"
             rf"|^[\s'‘“(]*(?:show|give|list|compare|what is|what['’]s)(?: me)? (?:the )?(?:{RESULT}s?|prices?) (?:for|at|from) (?:a )?(?:(?P<field2>{FIELD}) (?:of |from )?)?(?P<a2>{NUM}|\d+) (?:to|through|-) (?P<b2>{NUM})(?: (?P<field3>{FIELD}))?,?(?: (?:in|by|with) (?:steps? of |increments of )?(?P<step2>{NUM}))?(?: steps?)?{_ENDS}")
_PARTS = lazy(rf"^[\s'‘“(]*{_ABOUT}(?P<n>{NUM}|\d+)\s?(?:번|회|차례|개월|달)?(?:에|으로|로|에 ?걸쳐)?\s*(?:나눠서?|나누어|쪼개서?|분할(?:해서?|로)?)\s*(?:받으면|내면|받을 ?때|주면|하면|받는다면|결제하면|입금받으면|지급하면)?\s*,?\s*(?:한 ?번에|회당|1회(?:에|당)?|매번)?\s*(?:얼마)(?:야|씩이야|씩|예요|죠|지|인가요)?{_ENDS}")
_ONE_LINE = lazy(rf"^[\s'‘“(]*(?:(?P<job>{JOB})(?:서)?(?:를|을)?\s*)?(?:한 ?줄(?:로|만)|한 ?문장으로|간단(?:히|하게)|짧게)\s*(?:좀\s*)?(?:요약|정리|말|알려)\s?(?:해)?\s?(?:줘|주세요|줄래\??)?{_ENDS}"
                 rf"|^[\s'‘“(]*(?:summari[sz]e (?:it|this|that) in (?:one|a) (?:line|sentence)|in (?:one|a) (?:line|sentence)){_ENDS}")
_LAID_OUT = lazy(rf"^[\s'‘“(]*(?P<job>{JOB})(?:서|표)?(?:로|를|을)?\s*(?:(?:예쁘게|깔끔하게|보기 ?좋게|깨끗하게|잘|다시|한 ?번|좀)\s*)+(?:정리|보여|뽑아|만들어)\s?(?:해)?\s?(?:줘|주세요|줄래\??){_ENDS}"
                 rf"|^[\s'‘“(]*(?:lay out|clean up|format|show me) (?:the |my )?(?P<job2>{JOB}) (?:nicely|neatly|cleanly){_ENDS}")
_SAVED = lazy(rf"^[\s'‘“(]*(?:이거|이건|지금 ?(?:거|것|내용)|방금 ?(?:거|것)|{JOB}(?:서)?|이 ?(?:대화|내용))?(?:은|는|도|이|가)?\s*(?:다\s*)?(?:잘\s*)?(?:저장|기록|보관)(?:이|은)?\s*(?:됐|되었|돼 ?있|되어 ?있|된|되는|했)[가-힣 ]{{0,6}}{_ENDS}"
              rf"|^[\s'‘“(]*(?:is|was|did) (?:this|it|that|you)(?: get| all)? (?:saved?|stored?|recorded){_ENDS}")
_CUT = lazy(rf"^[\s'‘“(]*(?:[가-힣]{{2,6}}(?:가|이|에서|측에서|쪽에서)\s*)?(?P<n>{NUM})(?:을|를|만)?\s*(?:더\s*)?(?:깎아|깍아|할인해|빼|{FIELD}\s?해)\s?(?:달라(?:는데|고 ?하는데|네|고 ?해)|줄래|주면|준다면)\s*,?\s*(?:그렇게 ?(?:하면|해 ?주면)|그러면|그럼)?\s*(?:우리(?:가|는)?\s*)?(?:얼마|총액|합계)?[가-힣 ]{{0,12}}{_ENDS}")
_MARGIN = lazy(rf"^[\s'‘“(]*(?:개당\s*)?원가(?:가|는|이)?\s*(?P<n>{NUM})(?:이면|이고|인데|면|일 ?때)\s*,?\s*(?:{FIELD}\s*(?P<off>{NUM})\s*(?:했을 ?때|하면|해도|넣으면|적용하면|이면)\s*)?(?:(?:얼마|몇 ?원)\s*(?:나\s*)?(?:남|벌|이익)|이익(?:이|은)?\s*얼마|마진(?:이|은)?\s*얼마)[가-힣 ]{{0,6}}{_ENDS}")
_UNIT_PRICE = lazy(rf"^[\s'‘“(]*(?P<item>{ITEM})(?:은|는|이|가)?\s*(?:개당|하나에|한 ?개에?|{FIELD})(?:은|는|이|가)?\s*얼마(?:였지|였더라|였어|야|지|죠|예요|인가요){_ENDS}")
_EACH_TAX = lazy(rf"^[\s'‘“(]*(?:항목별(?:로)?|품목별(?:로)?|각 ?항목(?:의)?|항목마다)\s*{FIELD}?\s*(?:부가세\s*)?포함(?:한|된|해서)?\s*(?:금액|가격|값|얼마)?(?:을|를|은|는|이|가)?\s*(?:각각\s*)?{_ASKS}{_ENDS}")
_HOW_MANY_IN_ALL = lazy(rf"^[\s'‘“(]*(?P<items>{ITEM}(?:\s*(?:,|이?랑|하고|과|와)\s*{ITEM})*)(?:을|를|은|는)?\s*(?:다\s*|모두\s*|전부\s*)?(?:합쳐서?|합하면|합치면|더하면|합해서)?\s*(?:모두\s*|총\s*|전부\s*)?몇\s*(?:개|대)(?:야|지|예요|인가요|죠|입니까){_ENDS}"
                        rf"|^[\s'‘“(]*how many (?P<items2>{ITEM}(?:(?:,| and|,? and) {ITEM})*)(?: are there)?(?: in all| altogether| in total)?{_ENDS}")
_SEVERAL = lazy(rf"^[\s'‘“(]*(?:(?:show|tell|give)(?: me)? |what (?:are|is) )?(?P<rows>(?:the )?(?:{JOB}(?:서)?(?:의|은|는)?\s*)?{RESULT}(?:\s*(?:,|이?랑|하고|과|와|및|그리고|and)\s*(?:the )?(?:{JOB}(?:서)?(?:의|은|는)?\s*)?{RESULT}){{1,4}})(?:을|를|은|는|이|가)?\s*(?:같이\s*|각각\s*|다\s*|둘 ?다\s*)?(?:{_ASKS})?{_ENDS}")
_ALL_WORK = lazy(rf"^[\s'‘“(]*(?:{JOB}(?:서)?\s*)?(?:{RESULT}|금액)(?:을|를)?\s*(?:전부|모두|다|싹)?\s*(?:합치면|더하면|합하면|합쳐서?|합산하면)\s*(?:전부|모두|다)?\s*(?:얼마)[가-힣]{{0,4}}{_ENDS}"
                 rf"|^[\s'‘“(]*what do (?:all )?(?:the |my )?(?:{RESULT}|{JOB})s? (?:add up|come) to(?: in all| together)?{_ENDS}")
_IF_YEARS = lazy(rf"^[\s'‘“(]*(?P<field>{FIELD})(?:이|가|을|를|은|는)?\s*(?P<y>{NUM})\s*(?P<m>{NUM})(?:이면|면|이라면|일 ?때|으로 ?하면)(?:은|는)?\s*(?:얼마[가-힣]*)?{_ENDS}")


class _Case(NamedTuple):
    job: Any
    state: State        # with all of its work done
    end: str            # the claim that is its amount


class _Q:
    def __init__(self, a: "Agent", text: str, said: worded.Said) -> None:
        self.a, self.text, self.said, self.say = a, text, said, inquiry._Words(a.lang)

    def number(self, mark: Optional[str]) -> Any:
        return self.said.numbers.get(mark or "")

    def case(self, *marks: Optional[str]) -> Optional[_Case]:
        """The work a question is about: the one its marks name, else the newest that ends in an amount."""
        jobs, end = list(self.said.jobs), ""
        for m in marks:
            names = self.said.names.get(m or "", []) if m else []
            if names:
                here = [j for j in jobs if any(x.job.skill.name == j.skill.name for x in names)]
                if not here:
                    return None
                jobs = here
                end = next((x.cid for x in names if x.job.skill.name == jobs[0].skill.name and RESULT[1] <= (m or "") <= RESULT[3]), end)
        found = onward._end(jobs)
        if found is None:
            return None
        job, state, c = found
        return _Case(job, state, end if end and state.get(end) is not None and _is(state.get(end).value) else self.main(job, state, c))

    @staticmethod
    def main(job: Any, state: State, last: Claim) -> str:
        """The amount the work is about: the one decided last, or the first its plan tells ("매달 1,264,812원" of a loan)."""
        plan = next((str(state.get(w).value) for w in reversed(job.skill.produces) if state.get(w) is not None and type(state.get(w).value) is str), "")
        if last.type == DECISION or not plan:
            return last.id
        told = {w: plan.find(i18n.number(state.get(w).value)) for w in job.skill.produces if state.get(w) is not None and _is(state.get(w).value)}
        return min((w for w in told if told[w] >= 0), key=lambda w: told[w], default=last.id)

    def tell(self, said: str, ref: str = "main") -> List["Answer"]:
        self.a.n += 1
        return notes.tell(self.a, self.text, self.a.n, "confirm", said, ref)

    def show(self, x: _Case, value: Any, cid: str = "") -> str:
        cid = cid or x.end
        if x.state.get(x.job.skill.name + ".currency") is not None:
            return onward._money(x.state, value)
        return self.say.exact(x.job.skill, cid, value) if type(value) is int else i18n.number(round(value, 2))

    def label(self, x: _Case, cid: str = "") -> str:
        c = x.state.get(cid or x.end)
        return c.label if c is not None and c.label else x.job.skill.label(cid or x.end)

    def input(self, x: _Case, item: Optional[str], field: Optional[str], letter: str = "") -> str:
        """The input of this work an item and a field word name, "" when there is none."""
        name = x.job.skill.name
        if item:
            i = next((y.item for y in self.said.names.get(item, []) if y.job.skill.name == name), 0)
            f = next((y.cid for y in self.said.names.get(field or "", []) if y.job.skill.name == name and len(y.cid) == 1), letter)
            cid = f"{name}.{f}{i}"
        else:
            cid = next((y.cid for y in self.said.names.get(field or "", []) if y.job.skill.name == name and len(y.cid) > 1), "")
        return cid if cid in x.job.skill._items else ""

    def tried(self, x: _Case, changes: Dict[str, Any]) -> Any:
        """The amount of the work with `changes`, None when it cannot be worked out."""
        skill = x.job.skill
        if any(skill._outside(cid, v) for cid, v in changes.items()):
            return None
        made = []
        for cid, v in changes.items():
            c = x.state.get(cid)
            made.append(Claim(cid, c.type if c is not None else skill._items[cid]["type"], v, "probe", label=c.label if c is not None else skill.label(cid)))
        out = limits._trial(skill, x.job.state, made, None).get(x.end)
        return out.value if out is not None and _is(out.value) else None

    def quantity(self, x: _Case, item: Optional[str] = None) -> str:
        if item:
            return self.input(x, item, None, "q")
        name = x.job.skill.name
        if name + ".qty" in x.job.skill._items:
            return name + ".qty"
        rows = [f"{name}.q{i}" for i, _ in getattr(x.job.skill, "items", ()) if f"{name}.q{i}" in x.job.skill._items]
        return rows[0] if len(rows) == 1 else ""

    # --- one reader for each kind ---------------------------------------------------------------------------------------------
    def top(self, m: "re.Match[str]") -> Optional[str]:
        g, say = m.groupdict(), self.say
        x, n = self.case(g["job"] or g["job2"], g["result"] or g["result2"]), self.number(g["n"] or g["n2"])
        if x is None or n.unit in ("pct", "cnt", "time") and not g["result"]:
            return None
        now = x.state.get(x.end).value
        if abs(now - n.value) < 0.005:
            why = self.sums(x)
            return say(f"네, 맞습니다. {i18n.josa(self.label(x), '은/는')} {self.show(x, now)}입니다.{why}", f"Yes, that is right. The {self.label(x)} is {self.show(x, now)}.{why}")
        other = next((c for c in x.state if c.id.startswith(x.job.skill.name + ".") and "#" not in c.id and c.value == n.value and c.label and (c.id in x.job.skill._items or c.id in x.job.skill.work)), None)
        more = say(f" {i18n.number(n.value)}은 {c_label(other)}입니다.", f" {i18n.number(n.value)} is the {c_label(other)}.") if other is not None else ""
        return say(f"아니요, {i18n.josa(self.label(x), '은/는')} {i18n.number(n.value)}이 아니라 {self.show(x, now)}입니다.{more}{self.sums(x)}",
                   f"No, the {self.label(x)} is {self.show(x, now)}, not {i18n.number(n.value)}.{more}{self.sums(x)}")

    def sums(self, x: _Case) -> str:
        from . import explain
        rule = explain.rule(x.job.skill, x.state, x.end, self.say.ko)
        return self.say(f" 계산식: {rule}.", f" Worked out as {rule}.") if rule else ""

    def over(self, m: "re.Match[str]") -> Optional[str]:
        g, say = m.groupdict(), self.say
        x, n = self.case(g["job"], g["result"] or g["result2"]), self.number(g["n"] or g["n2"])
        if x is None or n.unit in ("pct", "cnt", "time") or n.value < 100:
            return None
        now, lead = x.state.get(x.end).value, ""
        if g["to"]:
            cid, to = self.input(x, g["item"], g["field"]), self.number(g["to"])
            now = self.tried(x, {cid: to.value}) if cid else None
            if now is None:
                return None
            offers.put(x.job.skill.name, x.job.ref, [(cid, to.value)])
            lead = say(f"{i18n.josa(self.label(x, cid), '을/를')} {i18n.josa(i18n.number(to.value), '으로/로')} 하면 ", f"With {self.label(x, cid)} {i18n.number(to.value)}, ")
        how = (g["how"] or g["how2"]).replace(" ", "")
        low = how in ("이하", "미만", "작", "적", "싸", "안넘", "under", "below", "less than")
        yes = now <= n.value if how in ("안넘", "이하") else now < n.value if low else now >= n.value if how == "이상" else now > n.value
        apart = abs(now - n.value)
        side = say("같습니다" if not apart else f"{i18n.number(round(apart, 2))} {'많습니다' if now > n.value else '적습니다'}", "the same" if not apart else f"{i18n.number(round(apart, 2))} {'more' if now > n.value else 'less'}")
        verdict = say(("네, " if yes else "아니요, ") + ("넘습니다" if now > n.value else "넘지 않습니다"), ("Yes, " if yes else "No, ") + ("it is over" if now > n.value else "it is not over"))
        tail = say(" 가정한 계산이라 저장된 값은 그대로입니다.", " Nothing stored was changed.") if g["to"] else ""
        return say(f"{verdict}. {lead}{i18n.josa(self.label(x), '은/는')} {self.show(x, now)}이고 {i18n.number(n.value)}보다 {side}.{tail}" if apart else f"{verdict}. {lead}{i18n.josa(self.label(x), '은/는')} {self.show(x, now)}으로 같습니다.{tail}",
                   f"{verdict}. {lead}{'t' if lead else 'T'}he {self.label(x)} is {self.show(x, now)}, {side} than {i18n.number(n.value)}.{tail}")

    def how_many(self, m: "re.Match[str]") -> Optional[str]:
        g, say = m.groupdict(), self.say
        x, n = self.case(g["job"], g["result"]), self.number(g["n"] or g["n2"] or g["n3"])
        if x is None or n.unit in ("pct", "cnt", "time") or not worded.quote(x.job):
            return None
        cid = self.quantity(x, g["item"] or g["item2"])
        if not cid:
            return None
        k = self.most(x, cid, n.value)
        if k is None:
            return None
        one = self.tried(x, {cid: k}) if k else None
        if not k:
            return say(f"하나도 살 수 없습니다. 1개면 {self.label(x)}이 {self.show(x, self.tried(x, {cid: 1}))}입니다.", f"Not even one: 1 comes to {self.show(x, self.tried(x, {cid: 1}))}.")
        offers.put(x.job.skill.name, x.job.ref, [(cid, k)])
        more = self.tried(x, {cid: k + 1})
        name = self.label(x, cid)
        return say(f"최대 {i18n.number(k)}개입니다. {name} {i18n.number(k)}개면 {i18n.josa(self.label(x), '이/가')} {self.show(x, one)}이고, {i18n.number(k + 1)}개면 {self.show(x, more)}이라 {i18n.josa(i18n.number(n.value), '을/를')} 넘습니다. 저장된 값은 그대로입니다.",
                   f"{i18n.number(k)} at most. {i18n.number(k)} come to {self.show(x, one)}, and {i18n.number(k + 1)} to {self.show(x, more)}, which is over {i18n.number(n.value)}. Nothing stored was changed.")

    def most(self, x: _Case, cid: str, top: Any) -> Optional[int]:
        """The largest whole `cid` whose result is no more than `top`."""
        def fits(k: int) -> bool:
            v = self.tried(x, {cid: k})
            return v is not None and v <= top
        if self.tried(x, {cid: 1}) is None:
            return None
        if not fits(1):
            return 0
        good, bad = 1, 2
        while bad <= MAX_COUNT and fits(bad):
            good, bad = bad, bad * 2
        if bad > MAX_COUNT:
            return None
        while bad - good > 1:
            mid = (good + bad) // 2
            good, bad = (mid, bad) if fits(mid) else (good, mid)
        return good

    def reach(self, m: "re.Match[str]") -> Optional[str]:
        """The value of an input a result needs, solved by halving: between what the input can be, the result only rises or falls."""
        g, say = m.groupdict(), self.say
        x, n = self.case(g["job"], g["result"]), self.number(g["n"] or g["n2"])
        cid = self.input(x, g["item"], g["field"] or g["field2"]) if x is not None else ""
        if not cid or n.unit in ("pct", "cnt", "time"):
            return None
        item = x.job.skill._items[cid]
        name, target = self.label(x, cid), n.value
        if cid == self.quantity(x, g["item"]):
            k = self.most(x, cid, target)
            if k is None:
                return None
            here, up = (self.tried(x, {cid: v}) if v else 0 for v in (k, k + 1))
            offers.put(x.job.skill.name, x.job.ref, [(cid, k if here == target else k + 1)])
            if here == target:
                return say(f"{name} {i18n.number(k)}개면 {i18n.josa(self.label(x), '이/가')} 정확히 {self.show(x, here)}입니다. 저장된 값은 그대로입니다.", f"{i18n.number(k)} come to exactly {self.show(x, here)}. Nothing stored was changed.")
            return say(f"{name} {i18n.number(k + 1)}개부터 {i18n.josa(i18n.number(target), '을/를')} 넘습니다. {i18n.number(k)}개면 {self.show(x, here)}, {i18n.number(k + 1)}개면 {self.show(x, up)}입니다. 저장된 값은 그대로입니다.",
                       f"From {i18n.number(k + 1)} on it is over {i18n.number(target)}: {i18n.number(k)} come to {self.show(x, here)}, {i18n.number(k + 1)} to {self.show(x, up)}. Nothing stored was changed.")
        low, high = float(item.get("min", 0)), float(item.get("max", 10 ** 12))
        a, b = self.tried(x, {cid: low}), self.tried(x, {cid: high})
        if a is None or b is None or not min(a, b) <= target <= max(a, b):
            return say(f"{i18n.josa(name, '을/를')} 바꿔서는 {self.label(x)}이 {i18n.josa(i18n.number(target), '이/가')} 될 수 없습니다.", f"No {name} makes the {self.label(x)} {i18n.number(target)}.")
        for _ in range(60):
            mid = (low + high) / 2
            v = self.tried(x, {cid: mid})
            low, high = (mid, high) if v is not None and (v < target) == (a < b) else (low, mid)
        digits = 2 if item.get("unit") == "%" else 0
        value = round(high, digits)
        value = int(value) if float(value).is_integer() else value
        got = self.tried(x, {cid: value})
        unit = "%" if digits else ""
        offers.put(x.job.skill.name, x.job.ref, [(cid, value)])
        return say(f"{i18n.josa(name, '이/가')} {i18n.number(value)}{unit}면 {i18n.josa(self.label(x), '이/가')} {self.show(x, got)}입니다. 저장된 값은 그대로입니다.", f"A {name} of {i18n.number(value)}{unit} makes the {self.label(x)} {self.show(x, got)}. Nothing stored was changed.")

    def versus(self, m: "re.Match[str]") -> Optional[str]:
        g = m.groupdict()
        x = self.case(g["field"] or g["field2"])
        cid = self.input(x, g["item"], g["field"] or g["field2"]) if x is not None else ""
        values = [self.said.numbers[c].value for c in (g["ns"] or g["ns2"]) if c in self.said.numbers]
        return self.table(x, cid, values, better=True) if cid else None

    def span(self, m: "re.Match[str]") -> Optional[str]:
        g = m.groupdict()
        field = g["field"] or g["field2"] or g["field3"]
        x = self.case(g["item"] or field)
        if x is None:
            return None
        cid = self.input(x, g["item"], field, "q") if g["item"] or field else self.quantity(x)
        first, last = g["a"] or g["a2"], self.number(g["b"] or g["b2"])
        a = self.number(first).value if first in self.said.numbers else float(first)
        step = self.number(g["step"] or g["step2"])
        by = step.value if step is not None else 1 if last.value - a <= MAX_CASES else 0
        if not cid or not by or by <= 0 or not a < last.value or (last.value - a) / by > MAX_CASES * 2 or last.unit == "pct" and x.job.skill._items[cid].get("unit") != "%":
            return None
        count = int(math.floor((last.value - a) / by + 1e-9)) + 1
        return self.table(x, cid, [i18n_tidy(a + by * k) for k in range(count)])

    def table(self, x: _Case, cid: str, values: Sequence[Any], better: bool = False) -> Optional[str]:
        say, rows = self.say, []
        for v in values:
            got = self.tried(x, {cid: v})
            if got is None:
                return None
            offers.put(x.job.skill.name, x.job.ref, [(cid, v)])
            rows.append((v, got))
        unit = "%" if x.job.skill._items[cid].get("unit") == "%" else ""
        lines = "\n".join(f"- {self.label(x, cid)} {i18n.number(v)}{unit}: {self.show(x, got)}" for v, got in rows)
        out = say(f"{i18n.josa(self.label(x, cid), '을/를')} 바꿨을 때의 {self.label(x)}입니다.\n{lines}\n", f"The {self.label(x)} for each {self.label(x, cid)}:\n{lines}\n")
        if better and len({got for _, got in rows}) > 1:
            low, high = min(rows, key=lambda r: r[1]), max(rows, key=lambda r: r[1])
            out += say(f"내는 쪽은 {i18n.josa(i18n.number(low[0]) + unit, '이/가')}, 받는 쪽은 {i18n.josa(i18n.number(high[0]) + unit, '이/가')} 유리하고 차이는 {self.show(x, high[1] - low[1])}입니다. ", f"{i18n.number(low[0])}{unit} is better for who pays, {i18n.number(high[0])}{unit} for who is paid; they are {self.show(x, high[1] - low[1])} apart. ")
        return out + say("저장된 값은 그대로입니다.", "Nothing stored was changed.")

    def parts(self, m: "re.Match[str]") -> Optional[str]:
        x = self.case(m.group("job"), m.group("result"))
        n = self.number(m.group("n"))
        k = n.value if n is not None else int(re.sub(r"\D", "", m.group("n")))
        if x is None or type(k) is not int or not 2 <= k <= 1000 or n is not None and n.unit not in ("", "cnt"):
            return None
        now = x.state.get(x.end).value
        each, left = int(now // k), round(now - int(now // k) * k, 2)
        more = self.say(f" 나누고 남는 {i18n.number(left)}은 마지막 회차에 더합니다.", f" The {i18n.number(left)} left over goes to the last one.") if left else ""
        return self.say(f"{self.label(x)} {i18n.josa(self.show(x, now), '을/를')} {k}번에 나누면 한 번에 {self.show(x, each)}입니다.{more}", f"{self.show(x, now)} in {k} parts is {self.show(x, each)} each.{more}")

    def one_line(self, m: "re.Match[str]") -> Optional[str]:
        x = self.case(m.group("job"))
        if x is None:
            return None
        skill = x.job.skill
        last = next((x.state.get(c) for c in reversed(skill.work) if x.state.get(c) is not None and isinstance(x.state.get(c).value, str)), None)
        now = self.show(x, x.state.get(x.end).value)
        head = f"{skill.title(self.text)}: {self.label(x)} {now}"
        return head + (f" ({last.value})" if last is not None else "") + "."

    def laid_out(self, m: "re.Match[str]") -> Optional[str]:
        x = self.case(m.group("job") or m.group("job2"))
        if x is None:
            return None
        skill, say = x.job.skill, self.say
        ids = [i["id"] for i in skill.inputs] + [c for c in skill.work if x.state.get(c) is not None and _is(x.state.get(c).value)]
        rows = [(x.state.get(c).label or skill.label(c), say.exact(skill, c, x.state.get(c).value)) for c in ids if x.state.get(c) is not None and x.state.get(c).value is not None]
        head = say(("항목", "값"), ("Item", "Value"))  # type: ignore[arg-type]
        return f"{skill.title(self.text)}\n\n| {head[0]} | {head[1]} |\n| --- | ---: |\n" + "\n".join(f"| {k} | {v} |" for k, v in rows)

    def saved(self, m: "re.Match[str]") -> Optional[str]:
        a, x = self.a, self.case()
        last = (a.repo.rev("main") or "")[:7]
        now = self.say(f" 지금 {self.label(x)}은 {self.show(x, x.state.get(x.end).value)}입니다.", f" The {self.label(x)} is {self.show(x, x.state.get(x.end).value)} now.") if x is not None else ""
        if a.open_tasks():
            return self.say(f"말씀하신 내용은 저장했고, 진행 중인 작업은 끝나면 결과까지 저장합니다.{now}", f"What you said is saved; the work in progress is saved with its result when it is done.{now}")
        return self.say(f"네, 저장됐습니다. 이 대화의 값과 이력은 Git 저장소의 main(커밋 {last})에 있고, 프로그램을 다시 열어도 이어집니다.{now}",
                        f"Yes, it is saved. The values and their history are on main in the Git repository (commit {last}), and are there when you open it again.{now}")

    def cut(self, m: "re.Match[str]") -> Optional[str]:
        """"거래처가 5% 깎아달라는데": what it comes to with that discount."""
        n, x, say = self.number(m.group("n")), self.case(), self.say
        x = next((_Case(f[0], f[1], f[2].id) for j in self.said.jobs if worded.quote(j) for f in [onward._end([j])] if f), x)
        if x is None or not worded.quote(x.job) or n.unit not in ("pct", "won"):
            return None
        name, now = x.job.skill.name, x.state.get(x.end).value
        cid = name + (".discount" if n.unit == "pct" else ".cut")
        got = self.tried(x, {cid: n.value}) if cid in x.job.skill._items else None
        if got is None:
            return None
        offers.put(name, x.job.ref, [(cid, n.value)])
        shown = f"{i18n.number(n.value)}{'%' if n.unit == 'pct' else say('원', ' won')}"
        return say(f"{shown} 할인하면 {i18n.josa(self.label(x), '은/는')} {self.show(x, got)}입니다. 지금 {self.show(x, now)}보다 {self.show(x, abs(now - got))} {'적습니다' if got < now else '많습니다'}. 저장된 값은 그대로입니다. 적용하려면 ‘그걸로 해줘’라고 보내 주세요.",
                   f"With {shown} off, the {self.label(x)} is {self.show(x, got)}, {self.show(x, abs(now - got))} {'less' if got < now else 'more'} than now. Nothing stored was changed.")

    def margin(self, m: "re.Match[str]") -> Optional[str]:
        """What is left of the amount before VAT when each one costs that much."""
        cost, off, x, say = self.number(m.group("n")), self.number(m.group("off")), self.case(), self.say
        if x is None or x.job.skill.name != "invoice" or cost.unit not in ("won", "") or off is not None and off.unit not in ("pct", ""):
            return None
        changes = {"invoice.discount": off.value} if off is not None else {}
        net = self.tried(_Case(x.job, x.state, "invoice.net"), changes)
        q = x.state.get("invoice.qty").value
        if net is None:
            return None
        left = round(net - cost.value * q, 2)
        left = int(left) if float(left).is_integer() else left
        return say(f"{i18n.number(left)}원이 남습니다. 부가세를 뺀 공급가액 {i18n.number(net)}에서 원가 {i18n.number(cost.value)} × {i18n.number(q)} = {i18n.number(cost.value * q)}{i18n.josa(i18n.number(cost.value * q), '을/를')[len(i18n.number(cost.value * q)):]} 뺐습니다. 저장된 값은 그대로입니다.",
                   f"{i18n.number(left)} is left: {i18n.number(net)} before VAT less a cost of {i18n.number(cost.value * q)}. Nothing stored was changed.")

    def unit_price(self, m: "re.Match[str]") -> Optional[str]:
        x = self.case(m.group("item"))
        cid = self.input(x, m.group("item"), None, "u") if x is not None else ""
        if not cid or x.state.get(cid) is None:
            return None
        return f"{i18n.josa(self.label(x, cid), '은/는')} {self.show(x, x.state.get(cid).value, cid)}입니다."

    def each_tax(self, m: "re.Match[str]") -> Optional[str]:
        x = next((_Case(f[0], f[1], f[2].id) for j in self.said.jobs if getattr(j.skill, "kind", "") == lists.QUOTE for f in [onward._end([j])] if f), None)
        if x is None:
            return None
        name, get = x.job.skill.name, lambda c: x.state.get(c).value if x.state.get(c) is not None else 0  # noqa: E731
        rows = x.job.skill.amounts(x.state)
        total, summed = get(x.end), get(name + ".sum")
        if not summed or not rows or x.job.skill._has_terms(x.state):
            return None
        parts, left = [], total
        for k, (_, label, v) in enumerate(rows):   # what rounding leaves goes to the last one, so they add up to the total
            part = left if k == len(rows) - 1 else int(round(total * v / summed)) if type(total) is int else round(total * v / summed, 2)
            left = round(left - part, 2)
            parts.append(f"- {label}: {self.show(x, part)}")
        off = self.say(" 할인까지 나눠 넣은 금액입니다.", " The discount is shared among them.") if get(name + ".off") else ""
        return self.say("부가세를 포함한 항목별 금액입니다.\n" + "\n".join(parts) + f"\n모두 {self.show(x, total)}입니다.{off}", "Each item with VAT:\n" + "\n".join(parts) + f"\n{self.show(x, total)} in all.{off}")

    def in_all(self, m: "re.Match[str]") -> Optional[str]:
        marks = [c for c in m.group("items") or m.group("items2") if c in self.said.names]
        x = self.case(marks[0])
        if x is None or not hasattr(x.job.skill, "items"):
            return None
        ids = [self.input(x, c, None, "q") for c in marks]
        if not all(ids):
            return None
        rows = [(self.label(x, c).rsplit(" ", 1)[0], x.state.get(c).value) for c in ids]
        whole = i18n.number(sum(v for _, v in rows))
        sums = " + ".join(f"{k} {i18n.number(v)}" for k, v in rows)
        return self.say(f"{sums} = {whole}개입니다." if len(rows) > 1 else f"{rows[0][0]}는 {whole}개입니다.", f"{sums} = {whole}." if len(rows) > 1 else f"{whole}.")

    def several(self, m: "re.Match[str]") -> Optional[str]:
        """"견적 총액이랑 실수령액": each value, with the work it is of."""
        rows, of = [], None
        for c in m.group("rows"):
            if JOB[1] <= c <= JOB[3]:
                of = c
            elif RESULT[1] <= c <= RESULT[3]:
                names = self.said.names[c]
                mine = [y for y in names if of and any(z.job.skill.name == y.job.skill.name for z in self.said.names[of])] or names
                state = inquiry._finish(mine[0].job.skill, mine[0].job.state.copy())
                claim = state.get(mine[0].cid)
                if len({y.job.skill.name for y in mine}) > 1 or claim is None or claim.value is None:
                    return None
                rows.append((mine[0].job, claim, state))
        shown = [f"{c.label or c.id} {self.show(_Case(j, s, c.id), c.value) if _is(c.value) else c.value}" for j, c, s in rows]
        jobs = list(dict.fromkeys(j.skill.name for j, _, _ in rows))
        if len(jobs) > 1:
            shown = [f"{j.skill.title('').partition('(')[0]} {x}" for (j, _, _), x in zip(rows, shown)]
        return self.say(f"{', '.join(shown)}입니다.", f"{'; '.join(shown)}.")

    def all_work(self, m: "re.Match[str]") -> Optional[str]:
        found = [f for j in self.said.jobs for f in [onward._end([j])] if f and f[2].id.endswith(".total")]
        codes = {str(f[1].get(f[0].skill.name + ".currency").value) if f[1].get(f[0].skill.name + ".currency") else "KRW" for f in found}
        if len(found) < 2:
            return None
        if len(codes) > 1:
            return self.say(f"통화가 {', '.join(sorted(codes))}로 서로 달라 더하지 않았습니다.", f"The amounts are in {', '.join(sorted(codes))}, so I did not add them up.")
        rows = [(f[0].skill.title(""), f[2].value) for f in reversed(found)]
        sums = " + ".join(f"{k} {i18n.number(v)}" for k, v in rows)
        whole = i18n.number(sum(v for _, v in rows))
        return self.say(f"모두 {whole}입니다({sums}).", f"{whole} in all ({sums}).")

    def if_years(self, m: "re.Match[str]") -> Optional[str]:
        """"근속 7년 6개월이면?": two units of one input."""
        y, k = self.number(m.group("y")), self.number(m.group("m"))
        x = self.case(m.group("field"))
        cid = self.input(x, None, m.group("field")) if x is not None else ""
        if not cid or not y.word.endswith("년") or not k.word.endswith("개월") or "년" not in x.job.skill._items[cid].get("keywords", ()):
            return None
        value = i18n_tidy(y.value + k.value / 12)
        now, got = x.state.get(x.end).value, self.tried(x, {cid: value})
        if got is None:
            return None
        offers.put(x.job.skill.name, x.job.ref, [(cid, value)])
        return (f"{i18n.josa(self.label(x, cid), '이/가')} {y.word} {k.word}({i18n.number(round(value, 4))}년)이면 {i18n.josa(self.label(x), '은/는')} {self.show(x, got)}입니다. 지금은 {self.show(x, now)}입니다. 가정한 계산이라 저장된 값은 그대로입니다.")


def c_label(c: Any) -> str:
    return c.label if c is not None else ""


def i18n_tidy(x: Any) -> Any:
    x = round(float(x), 6)
    return int(x) if x.is_integer() else x


def _is(v: Any) -> bool:
    return type(v) in (int, float)


_READERS: Tuple[Tuple[Any, str], ...] = ((_TOP, "top"), (_OVER, "over"), (_HOW_MANY, "how_many"), (_REACH, "reach"), (_VERSUS, "versus"), (_SPAN, "span"), (_PARTS, "parts"), (_ONE_LINE, "one_line"), (_LAID_OUT, "laid_out"),
                                         (_SAVED, "saved"), (_CUT, "cut"), (_MARGIN, "margin"), (_UNIT_PRICE, "unit_price"), (_EACH_TAX, "each_tax"), (_HOW_MANY_IN_ALL, "in_all"), (_SEVERAL, "several"), (_ALL_WORK, "all_work"), (_IF_YEARS, "if_years"))


def _found(a: "Agent", text: str) -> Optional[Tuple["_Q", str]]:
    """(the question, what to answer) for a question of this module; "?" as the answer: work the sums out again."""
    if len(text) > 160 or not a.n:
        return None
    said = worded.read(a, " ".join(text.split()))
    if said is None:
        return None
    q = _Q(a, text, said)
    if _DOUBT.match(said.text):
        return q, "?"
    for pat, name in _READERS:
        m = pat.match(said.text)
        got = getattr(q, name)(m) if m else None
        if got:
            _log.info("%s: a question of the %s kind", text[:40], name)
            return q, got
    return None


def reads(a: "Agent", text: str) -> bool:
    """Whether `text` is a question this module answers: right after work of a model, only one that names work of GOA."""
    side, a._now.side = a._side, "goa"   # the work of GOA is what it can be about
    try:
        found = _found(a, text)
    finally:
        a._now.side = side
    offers.clear()
    if found is None:
        return False
    last = a.tasks[-1].skill if a.tasks else None
    return isinstance(last, SpecSkill) or last is None or bool(found[0].said.names)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    offers.clear()
    found = _found(a, text)
    if found is None:
        return None
    q, said = found
    if said != "?":
        return q.tell(said)
    m = _DOUBT.match(q.said.text)
    names = {x.job.skill.name for mark in m.groupdict().values() for x in q.said.names.get(mark or "", [])} if m else set()
    jobs = [j for j in q.said.jobs if not names or j.skill.name in names]
    a.n += 1
    got = onward.checked(a, text, a.n, jobs)
    if got is None:
        a.n -= 1
    return got


__all__ = ["answer", "reads"]
