"""What kind of thing a message says about a value: a supposition, something heard, a question for advice, or a value to use.

    SUPPOSED  "수량이 30이면?", "what if the price goes up 10%?"            nothing is set, the result is asked for
    HEARD     "경쟁사는 12000원이래", "last year the price was 11000"         somebody else's or an old value
    OPINION   "30개로 바꾸는 게 좋을까?", "should I change it to 30?"         advice is asked for, nothing is decided
    PLAIN     "수량이 25개였네요", "고객이 30개로 바꿔 달래"                   a value to use, or none of these

It is judged here only; what reads a message asks here first. A request passed on ("바꿔 달래") is a request, and so is a
message that asks for the change besides ("경쟁사가 12000원이래, 우리도 12000원으로 바꿔줘")."""
from __future__ import annotations

import re
from typing import List, NamedTuple

from . import numerals
from .patterns import lazy
from .skills import _QUESTION, _TELL

PLAIN, SUPPOSED, HEARD, OPINION = "", "supposed", "heard", "opinion"

_END = r"(?=[\s,?？.!]|$)"
IF_KO = lazy(r"만약|만일|[\d가-힣%]면(?:은|요)?" + _END)
IF_EN = lazy(r"\bif\b|\bsuppos(?:e|ing)\b|\bassum(?:e|ing)\b|\bhypothetically\b"
             r"|\bwould\b.*\b(?:be|cost|come|look|change|happen)\b")
# A request to change something, whatever condition it comes with ("괜찮으면 30개로 바꿔줘", "can you set it to 30?").
ORDER = lazy(r"(?:바꿔|바꾸어|고쳐|늘려|줄여|올려|낮춰|높여|내려|맞춰|잡아|짜|써|(?:변경|수정|정정|반영|적용|설정|준비|작성|진행)해"
             r"|(?<![가-힣])해) ?(?:줘|주세요|줄래|주실|줄 ?수|놔|둬|라(?![가-힣]))"
             r"|^\W*(?:(?:please|ok|okay|and|so|then|just),? )*(?:(?:can|could|would|will) you (?:please )?)?"
             r"(?:set|change|make|update|raise|lower|increase|decrease|reduce|cut|switch|use|keep|cap|put)\b"
             r"|,\s*(?:(?:please|then|just|can you|could you|would you|will you) )*"
             r"(?:set|change|make|update|raise|lower|increase|decrease|reduce|cut|switch)\b")
_WHAT_IF = lazy(r"\bwhat (?:if|happens|would)\b|\bhow much would\b")
_ASKS = lazy(r"(?:알려|보여|계산해|비교해|설명해|말해) ?(?:줘|주|봐)|궁금|\b(?:compare|explain|calculate)\b")

# A change somebody asks for through the user, or one the user has decided on.
_PASSED_ON = lazy(r"달래|달라(?:고|는|네|더|던|셔|십)|주래|(?:바꾸|고치|올리|내리|늘리|줄이|맞추|낮추|높이|하|잡|넣|빼|쓰|보내|만들)(?:으?래(?:요)?" + _END + r"|(?:으)?라(?:고|는|네|던|더라))"
                  r"|(?:하|바꾸|고치|올리|내리|늘리|줄이|맞추|낮추|높이|가)(?:자|기로|겠|는 ?게 ?(?:좋겠|낫겠|맞겠|맞아|좋아|나아))|할게|바꿀게|갈게|좋겠(?:어|습|네|다|고)"
                  r"|\b(?:said|says|told|asked|ask(?:s|ing)?|want(?:s|ed)?|request(?:s|ed)?|need(?:s|ed)?|would like|['’]d like)\b(?: (?:me|us|for|it|them))*(?: to (?:be |have |make |set |change |use |go )|: ?(?:change|set|make))"
                  r"|\b(?:wants?|asks? for|asked for|needs?|orders?|ordered|requests?|requested) (?:us )?(?:about |around )?[₩$]?\d"
                  r"|\blet['’]?s\b|\bi['’]?ll (?:go|take|use)\b|\bwe should (?:change|set|make|use|go)\b")
_ACT = lazy(r"(?:으로|로|만큼|게|를|을|%|더|개|원|명)\s*(?:다시 |바로 |좀 )?(?:바꿔|고쳐|늘려|줄여|올려|낮춰|높여|내려|맞춰|해|변경|수정|정정|부탁|적용해|반영해|추가해|빼) ?(?:줘|주|놔|둬|부탁|요|바랍|$)|(?:추가|제외|삭제|변경|수정|반영|적용)해 ?(?:줘|주)")

# Who or when it is a value of, when it is no value of this work.
_OTHERS_KO = (r"(?:경쟁사|경쟁 ?업체|타사|상대 ?(?:사|편|방)|(?:다른|옆|딴|이웃) ?(?:업체|회사|곳|데|가게|집|팀|부서|매장|사람(?:들)?)|남들|업계(?: ?평균)?|시장(?: ?(?:가|가격|평균))?|동종 ?업계|친구(?:네)?)")
_THEN_KO = r"(?:재작년|작년|지난 ?(?:번|해|달|주|분기|학기|시즌)|저번(?: ?(?:달|주))?|예전|옛날|과거|몇 ?(?:년|달) ?전|[\d]+ ?(?:년|달|개월|주) ?전|그 ?당시|그때|20[012]\d년)"
_BY_OTHERS = lazy(rf"(?<![가-힣])(?P<who>{_OTHERS_KO})(?:에서는|에서|에는|네는|은|는|이|가|도|의|에선)?(?:\s|$)"
                  r"|\b(?P<en>(?:(?:our|the|a|my|another|other|most|some) )?(?:competitors?|rivals?|(?:other|another) (?:vendor|company|shop|store|supplier|team|place|firm)s?|the market|the industry(?: average)?|market (?:price|average)))\b(?:['’]s)?")
_BACK_THEN = lazy(rf"(?<![가-힣\d])(?P<when>{_THEN_KO})(?:에는|에도|에|엔|은|는|의|까지는)?(?:\s|$)"
                  r"|\b(?P<en>last (?:year|month|week|quarter|time|season)|previously|back then|in the past|(?:\w+ )?(?:years?|months?|weeks?) ago|in 20[012]\d|used to)\b")
_WAS = lazy(r"(?:였|이었|했|썼|팔았|샀|냈|받았|줬|됐|들었|나갔|있었)(?:어요?|다|습니다|네요?|지요?|죠|음|는데요?|고요?|던|거든요?|대요?|답니다)?" + _END + r"|\b(?:was|were|had|used to|cost|sold|paid|charged|came)\b")
# "12000원이래", "13000원에 판대", "산다고 했어", "12000원이라던데"
_QUOTED = lazy(r"(?:이래|(?<=[\d개원명%일년월점회건대])래|(?:한|된|판|산|준|간|온|든|난|인|받는|있|없|크|작|높|낮|싸|비싸|했|었|았|였|겠)대|(?:이라|라|다|자|냐)(?:던데|더라|더군|더니|네))(?:요|고)?" + _END
                + r"|(?:이?라고|다고|자고)\s?(?:했|하던|하더|하네|합니다|해요?" + _END + r"|한다|들었|들은|그러|그랬|말했|말하|전했|알려|연락)"
                r"|(?:들었|들은 ?(?:바|적|얘기|말)|소문|카더라)"
                r"|\b(?:i (?:just )?hear[d]?|apparently|reportedly|rumou?r|according to|supposedly|(?:he|she|they|someone|somebody|the \w+|our \w+|my \w+) (?:says?|said|claims?|mentioned|told (?:me|us)))\b")
_SELLS = lazy(r"\b(?:is|are|sells?|charges?|offers?|has|have|pays?|costs?|gets?|does)\b")
_WHO = lazy(r"^\W*(?:(?:아|음|참|근데|그런데|방금|아까)\s+)*(?P<who>[가-힣]{1,10}?(?:님|들|사|처|팀)?)(?:이|가|은|는|께서|에서|한테서|에서는)\s"
            r"|\b(?P<en>(?:he|she|they|someone|somebody|(?:the|our|my) [a-z]+)) (?:says?|said|claims?|mentioned|told)\b")

# Advice asked for, or a thought still going on.
_ADVICE = lazy(r"(?:좋|나|낫|될|되|할|바꿀|올릴|내릴|늘릴|줄일|맞출|낮출|높일|갈|쓸|맞|괜찮|어떨|이상할|무리일|비쌀|쌀)(?:을|으)?까(?:요|나|봐)?(?:$|[\s?？.!])"
               r"|(?:하는|바꾸는|올리는|내리는|늘리는|줄이는|가는|맞추는|낮추는|높이는) ?(?:게|것이|건|편이) ?(?:좋|나|낫|맞|괜찮)[가-힣]{0,4}\s*[?？]"
               r"|(?:가능|괜찮|무리|적당|충분|합리적|비싼|싼 ?편)(?:해|한가|할지|한지|하나|하니|합니까|은가|을지|인가|이야|아|가)?(?:요)?\s*[?？]"
               r"|(?:할지|바꿀지|올릴지|내릴지|늘릴지|줄일지)\s*(?:말지)?\s*(?:고민|생각|모르|검토|결정)|고민 ?중|생각 ?중|검토 ?중|고민(?:이야|돼|되네|입니다)"
               r"|어떻게 ?생각|네 ?생각|의견"
               r"|\bshould (?:i|we|it|the)\b|\bdo you think\b|\bwhat do you think\b|\bis it (?:better|worth|wise|smart|ok|okay|a good idea|possible|reasonable)\b"
               r"|\bwould it be (?:better|wise|smart|ok|okay|a good idea|possible|reasonable)\b|\b(?:i['’]?m|we['’]?re|i am|we are|still) (?:thinking (?:of|about)|considering|wondering|not sure|unsure)\b"
               r"|\b(?:feasible|advisable)\b")
# "do build and test at the same time" is an order, "do we have to ..." and "do planning and build overlap?" are questions
_DO_IT = lazy(r"^\s*(?:please\s+)?do (?!i\b|we\b|you\b|they\b|it\b|the\b|any\b)[^?？]*$")
_AMOUNT = lazy(r"\d|(?<![가-힣])[일이삼사오육칠팔구십백천만억 ]*[십백천만억] ?(?:원|개|명|건|시간|일|년|개월)|(?:두|세|네|다섯|열) ?(?:배|개|명|건|달|시간)|절반|\b(?:double|twice|half|triple|(?:" + numerals._EN_WORD + r"))\b")
_HOW_FAR = lazy(r"몇|얼마|언제|며칠|최대|최소|\bhow (?:many|much|long|far)\b")
_CLAUSE = lazy(r"(?<=[.!?。？])\s+|\n+|;\s*")


def asks(t: str) -> bool:
    """Whether `t` (lowercased) is a question or asks to be told something."""
    return bool("?" in t or "？" in t or re.search(_QUESTION, t) or re.search(_TELL, t) or _ASKS.search(t))


def does(t: str) -> bool:
    """Whether `t` (lowercased) opens as an order with "do", which reads as a question everywhere else."""
    return _DO_IT.search(t) is not None


def supposes(t: str) -> bool:
    """Whether `t` (lowercased) asks what would come of a value, and does not ask to set it."""
    if _WHAT_IF.search(t):
        return True
    return bool((IF_KO.search(t) or IF_EN.search(t)) and asks(t) and not ORDER.search(t))


class Said(NamedTuple):
    kind: str
    whose: str    # HEARD: whose or which time's value it is ("경쟁사", "작년", "last year"), as said; "" when nobody is named


def _wants(t: str) -> bool:
    return bool(ORDER.search(t) or _ACT.search(t) or _PASSED_ON.search(t))


def judge(text: str) -> Said:
    """What `text` says as a whole."""
    t = text.lower().strip()
    if len(t) > 1000 or not _AMOUNT.search(t):
        return Said(SUPPOSED if len(t) <= 8000 and supposes(t) else PLAIN, "")
    advice = _ADVICE.search(t)
    if _wants(t) and not (advice and not ORDER.search(t) and not _ACT.search(t)):
        return Said(PLAIN, "")
    if advice and not _HOW_FAR.search(t):  # "수량이 몇 개까지 가능해?" asks for a number
        return Said(OPINION, "")
    asked = asks(t)
    whose = _BY_OTHERS.search(t)
    when = _BACK_THEN.search(t)
    quoted = _QUOTED.search(t)
    if not asked and (quoted or when and _WAS.search(t) or whose and (_WAS.search(t) or _SELLS.search(t) or whose.group("who"))):
        m = whose or when or _WHO.search(t)
        name = next((g for g in m.groups() if g), "") if m else ""
        return Said(HEARD, re.sub(r"^(?:the|a|our|my) ", "", name))
    return Said(SUPPOSED if supposes(t) else PLAIN, "")


def clauses(text: str) -> List[str]:
    """The sentences of `text`."""
    return [c for c in _CLAUSE.split(text) if c and c.strip()] if len(text) <= 1000 else [text]


__all__ = ["HEARD", "IF_EN", "IF_KO", "OPINION", "ORDER", "PLAIN", "SUPPOSED", "Said", "asks", "clauses", "judge", "supposes"]
