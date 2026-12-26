"""What kind of thing a message says about a value: a supposition, something heard, a question for advice, or a value to use.

    SUPPOSED  "수량이 30이면?", "what if the price goes up 10%?"            nothing is set, the result is asked for
    HEARD     "경쟁사는 12000원이래", "last year the price was 11000"         somebody else's or an old value
    OPINION   "30개로 바꾸는 게 좋을까?", "should I change it to 30?"         advice is asked for, nothing is decided
    CALLED_OFF "30개로 바꾸기로 했다가 취소했어"                             a change that was planned and dropped
    MISTAKEN  "30개인 줄 알았는데 아니었어", "I thought it was 30"           what somebody believed, no value now
    MAYBE     "나중에 30개로 바꿀 수도 있어", "we might raise it later"        a change nobody has decided on
    LATER     "내년에는 30개로 올릴 예정이야"                                 a value of a later time, not of now
    NEARLY    "10개 팔 뻔했어", "we almost sold 10"                      it did not happen
    BOOKED    "10개 예약됐어", "10 of them are reserved"                 promised, not gone yet
    NOT_FINAL "단가 18000원은 아직 확정 아니야", "that price isn't final"   a value still open
    ANOTHER   "비슷한 제품은 12000원이야", "the old price was 12000"       a value of another thing
    ALLOWED   "30개까지는 괜찮아", "up to 30 units is fine"                  what would be fine, not what it is
    PLAIN     "수량이 25개였네요", "고객이 30개로 바꿔 달래"                   a value to use, or none of these

It is judged here only; what reads a message asks here first. A request passed on ("바꿔 달래") is a request, and so is a
message that asks for the change besides ("경쟁사가 12000원이래, 우리도 12000원으로 바꿔줘")."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

from . import numerals
from .patterns import lazy
from .skills import _QUESTION, _TELL

PLAIN, SUPPOSED, HEARD, OPINION = "", "supposed", "heard", "opinion"
CALLED_OFF, MISTAKEN, MAYBE, LATER, ALLOWED = "called_off", "mistaken", "maybe", "later", "allowed"
NEARLY, BOOKED, NOT_FINAL, ANOTHER = "nearly", "booked", "not_final", "another"
UNDECIDED = (CALLED_OFF, MISTAKEN, MAYBE, LATER, ALLOWED, NEARLY, BOOKED, NOT_FINAL, ANOTHER)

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

# Said of a value, and still no value to use: these come before anything that reads a wish for a change.
_CALLED_OFF = lazy(r"(?:기로 ?(?:했|하)|려고 ?(?:했|하)|려(?:다|했)|자고 ?(?:했|하)|ㄹ까 ?(?:했|하)|까 ?했|(?:었|았|했|꿨|렸|췄|였)다)[가-힣]{0,4}[\s,]*(?:결국 |그냥 |다시 |도로 |바로 |나중에 )*(?:취소|철회|그만|말았|말기로|관두|관뒀|접었|접기로|없던 ?(?:일|걸)|무산|보류|포기|원래대로|안 ?(?:하기로|했|바꾸|바꿨|하려)|하지 ?않)"
                      r"|\b(?:was|were|had|have|planned|decided|wanted|meant|intended)\b.{0,80}\b(?:but|then|and then)\b.{0,40}\b(?:cancell?ed|called (?:it )?off|dropped (?:it|that|the)|changed (?:my|our) minds?|decided (?:not to|against)|didn['’]?t|did not|gave up|scrapped|never mind)\b")
_MISTAKEN = lazy(r"(?:인|는|은|ㄴ|된|한|던|일) ?줄(?:로|만)? ?(?:알았|착각|생각했)|(?:이라|라|다)고 ?(?:착각|오해|잘못 ?알)|잘못 ?알(?:고|았)"
                    r"|\b(?:i|we) (?:(?:had )?thought|assumed|believed|was under the impression|mistakenly thought)\b.{0,60}\b(?:was|were|would be|had been)\b")
_MAYBE = lazy(r"(?:ㄹ|을|할|꿀|릴|출|일|갈|칠|쓸|될|높일|살) ?(?:수도 ?있|지도 ?(?:모르|몰)|지 ?모르)|(?:바꾸|올리|내리|늘리|줄이|고치|하|낮추|높이|변경하|조정하)게 ?될 ?(?:수|지|것 ?같)"
                 r"|\b(?:might|may|could)\b (?:\w+ ){0,2}?(?:be |have to |need to |want to )?(?:chang|rais|lower|increas|decreas|reduc|cut|mov|switch|updat|go |become|end up)\w*|\b(?:perhaps|maybe) (?:we|i)['’]?(?:ll| will| might| could)?\b.{0,60}\blater\b")
_LATER_KO = r"(?:내년|내후년|후년|다음 ?(?:달|주|해|분기|학기|시즌|번)|다다음 ?(?:달|주)|(?:하|상)반기|연말|연초|나중|추후|향후|언젠가|몇 ?(?:년|달|개월) ?(?:뒤|후)|[\d]+ ?(?:년|달|개월|주) ?(?:뒤|후))"
_LATER = lazy(rf"(?<![가-힣])(?P<when>{_LATER_KO})(?:에는|에|부터는|부터|엔|은|는|쯤|까지)?\s.{{0,80}}(?:예정|계획|할 ?거|ㄹ ?거|(?:꿀|릴|출|일|갈|될|칠) ?(?:거|것|생각|듯)|할 ?(?:생각|것)|기로 ?(?:했|돼|되)|(?:오른|오르|내린|바뀐|된)다)"
                 r"|\b(?:will|plan(?:s|ning)? to|going to|expect to|intend to|is due to)\b.{0,80}\b(?P<en>next (?:year|month|quarter|season|week)|later(?: this year)?|in (?:a few|\d+|two|three|six) (?:years?|months?|weeks?)|someday)\b"
                 r"|\b(?P<en2>next (?:year|month|quarter|season|week)|in (?:a few|\d+|two|three|six) (?:years?|months?|weeks?)|someday)\b.{0,80}\b(?:will|plan(?:s|ning)? to|going to|expect to|intend to)\b")
LATER_WORD = lazy(rf"(?<![가-힣])(?P<when>{_LATER_KO})(?:에는|에|의|은|는)?\s|\b(?P<en>next (?:year|month|quarter|season))\b")
_ALLOWED = lazy(r"(?:까지(?:는|도|야|면)?|이하(?:면|라면)?|이내(?:면|라면)?|정도(?:는|까지는|면)?|안쪽(?:이면)?)\s*(?:다 |모두 |충분히 |그럭저럭 |얼마든지 )*(?:괜찮|가능|허용|감당|상관 ?없|문제 ?없|좋아|무방|돼(?:요)?" + _END + r"|됩니다|되니까|버틸)"
                   r"|\b(?:up to|as (?:many|much|high|low) as|anything (?:up to|under|below)|at most)\b.{0,60}\b(?:is|are|would be|['’]s) (?:still |also |all |totally |perfectly )*(?:fine|ok|okay|acceptable|alright|all right|possible|good|allowed)\b"
                   r"|\b(?:can|could) (?:go|take|handle|accept|do|afford) (?:\w+ )?(?:up to|as (?:many|much|high|low) as)\b")

# Advice asked for, or a thought still going on.
_ADVICE = lazy(r"(?:좋|나|낫|될|되|할|바꿀|올릴|내릴|늘릴|줄일|맞출|낮출|높일|갈|쓸|맞|괜찮|어떨|이상할|무리일|비쌀|쌀)(?:을|으)?까(?:요|나|봐)?(?:$|[\s?？.!])"
               r"|(?:하는|바꾸는|올리는|내리는|늘리는|줄이는|가는|맞추는|낮추는|높이는) ?(?:게|것이|건|편이) ?(?:좋|나|낫|맞|괜찮)[가-힣]{0,4}\s*[?？]"
               r"|(?:가능|괜찮|무리|적당|충분|합리적|비싼|싼 ?편)(?:해|한가|할지|한지|하나|하니|합니까|은가|을지|인가|이야|아|가)?(?:요)?\s*[?？]"
               r"|(?:할지|바꿀지|올릴지|내릴지|늘릴지|줄일지)\s*(?:말지)?\s*(?:고민|생각|모르|검토|결정)|고민 ?중|생각 ?중|검토 ?중|고민(?:이야|돼|되네|입니다)"
               r"|어떻게 ?생각|네 ?생각|의견"
               r"|\bshould (?:i|we|it|the)\b|\bdo you think\b|\bwhat do you think\b|\bis it (?:better|worth|wise|smart|ok|okay|a good idea|possible|reasonable)\b"
               r"|\bwould it be (?:better|wise|smart|ok|okay|a good idea|possible|reasonable)\b|\b(?:i['’]?m|we['’]?re|i am|we are|still) (?:thinking (?:of|about)|considering|wondering|not sure|unsure)\b"
               r"|(?:[해꿔려여춰아어워내빼써]|바꾸어)도 ?(?:돼|되|될까|괜찮|좋|상관 ?없)[가-힣]{0,4}\s*[?？]|면\s?(?:이득|이익|손해|남는 ?장사|유리|불리|나을|괜찮|돼|되)[가-힣]{0,5}\s*[?？]"
               r"|\b(?:feasible|advisable)\b|\b(?:can|could|may) (?:i|we) (?:change|set|raise|lower|cut|increase|reduce|make)\b.*[?]")
# Said to oneself: whether to change something is not decided, however plainly the new value is told.
_WAVERS = lazy(r"[가-힣](?:까|지)\s?말(?:까|지)(?:도)?(?:\s|[?？.,!~]|$)|(?:해|바꿔|올려|내려|늘려|줄여|낮춰|높여|넣어|빼|깎아|가|써|맞춰|줘)야\s?(?:하나|할까|되나|할지|할는지|할런지)(?:요|\s|[?？.,!~]|$)|[가-힣]려나(?:요|\s|[?？.,!~]|$)"
                r"|면\s?(?:어떡하|어떻게 ?하|어쩌)(?:지|나|죠)|(?:못|안)\s?정했|정하지\s?(?:못|않)|(?:할|될|갈|릴|꿀|일|출)지\s?(?:는\s?|도\s?|아직\s?|잘\s?)*(?:모르|고민|망설)|망설(?:여|이)|(?:까|을까)\s?(?:싶|생각 ?중|고민)"
                r"|\bi wonder\b|\bnot (?:yet )?(?:sure|certain|decided)\b|\bunsure\b|\bundecided\b|\bmaybe\b.{1,60}\bmaybe not\b|\bon the fence\b|\bhaven['’]?t decided\b|\bcan['’]?t decide\b")
# every alternative of _WAVERS holds one of these
_WAVER_WORDS = ("말까", "말지", "야", "려나", "어떡", "어떻", "어쩌", "정했", "정하지", "모르", "고민", "망설", "싶", "생각",
                "wonder", "not ", "unsure", "undecided", "maybe", "fence", "decide")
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


def wavers(t: str) -> bool:
    """Whether `t` (lowercased) only turns a change over in mind and gives no order after that."""
    if not any(w in t for w in _WAVER_WORDS):
        return False   # most messages: the pattern is not even compiled
    last = None
    for last in _WAVERS.finditer(t):
        pass
    return last is not None and len(t) <= 1000 and not ORDER.search(t, last.end())


class Said(NamedTuple):
    kind: str
    whose: str    # HEARD: whose or which time's value it is ("경쟁사", "작년", "last year"), as said; "" when nobody is named


def _wants(t: str) -> bool:
    return bool(ORDER.search(t) or _ACT.search(t) or _PASSED_ON.search(t))


# These hold whatever verb stands beside them: "바꾸는 건 내일 하자" orders nothing for now.
_L = "[" + "".join(chr(0xAC00 + i * 28 + 8) for i in range(399)) + "]"     # a syllable that ends in ㄹ: 팔릴, 늦어질, 할
_WISH = lazy(r"(?:해야|나을|좋을|맞을|필요할|되어야|돼야|괜찮을|바꿔야|올려야|내려야|늘려야|줄여야|맞는|맞춰야) ?(?:할 ?|될 ?)?(?:것|거|듯)")
_NEARLY = lazy(r"뻔 ?(?:했|하였|한)|\b(?:almost|nearly) (?:sold|bought|lost|broke|ordered|changed|raised|cut|used|went|got|threw|gave|shipped)\b|\b(?:was|were) about to\b.{0,60}\bbut\b")
_BOOKED = lazy(r"예약(?:이|은|만|을)?\s*(?:됐|되었|돼 ?있|된|들어왔|잡혔|받았|했|만 ?(?:됐|된))|(?:찜|선점)해 ?(?:뒀|놨)|\b(?:is|are|were|was|been|got) (?:\w+ )?(?:reserved|booked|on hold|pre-?ordered)\b")
_DROPPED = lazy(r"(?:거|건|것|계획|얘기|이야기|안|변경|인상|인하|주문|할인)(?:은|는|이|가)?\s*(?:전부 |다 |그냥 |결국 )*(?:취소(?:됐|되었|했|야|된)|없던 ?(?:일|걸|거)|무산|보류(?:됐|야|했|하기|하자|된)|엎어졌|물 ?건너|백지화)|안 ?(?:바꾸|올리|내리|늘리|줄이|하)기로 ?(?:했|됐|결정)"
                 r"|\b(?:changing|raising|lowering|the (?:change|raise|increase|cut|plan|idea|order)|plan|idea)\b.{0,60}\b(?:(?:is|was|got|has been) (?:cancell?ed|called off|off the table|dropped|scrapped|on hold)|fell through|is off)\b")
_NOT_FINAL = lazy(r"(?:확정|결정|결재|승인|합의|협의|픽스)(?:이|은|는|도|된 ?(?:건|게|것은)|난 ?(?:건|게))?\s*(?:아직\s*)?(?:아니|안 ?(?:됐|된|났|나|돼|이)|못 ?(?:했|받)|전이|이전|나지 ?않|되지 ?않|된 ?(?:게|건|것이) ?아니)|(?:정해진|정한|확실한|확정된) ?(?:건|게|것은|것이|값은|값이)?\s*(?:아직\s*)?아니|미확정|미정(?:이|\W*$)|가안(?:이|\W*$)|아직 ?(?:협의|검토|논의|조율) ?중|(?:협의|검토|논의|조율) ?중(?:이|인)"
                   r"|\b(?:is|are|['’]s|was)(?:n['’]?t| not) (?:yet )?(?:final|finali[sz]ed|confirmed|decided|settled|certain|agreed|official|approved)\b|\b(?:tentative|provisional|still (?:open|under discussion|being discussed|up in the air)|to be confirmed|tbd|tbc)\b")
_WHO_ELSE_KO = r"(?:신입|경력직?|인턴|수습|알바생?|아르바이트생?|계약직|팀장|대리|과장|부장|차장|후임|전임자?|동료|직원들?)"
_ANOTHER = lazy(rf"(?:비슷한|유사한|다른|딴|옛날?|이전|예전|구형|신형|경쟁|타사|저가형?|고급형?)\s*(?:제품|모델|상품|물건|품목|버전|견적|업체|거래처|회사|거)(?:은|는|이|가|의|도|엔|에는)?\s|짜리(?:도|는|가)\s*(?:있|많|나와|팔)|(?:^|[\s,]){_WHO_ELSE_KO}(?:의|은|는|들은)?\s+[가-힣 ]{{1,10}}(?:은|는|이|가)\s*[\d백천만억]"
                 r"|\b(?:a|an|the|some|any) (?:similar|different|another|older|other|comparable|competing|previous) (?:product|model|item|one|version|quote|unit|supplier|vendor|brand)s?\b|\banother (?:product|model|item|one|version|supplier|vendor|brand)\b|\bthe (?:old|previous|original|former|earlier|initial) [a-z ]{1,24}? (?:was|used to be|had been)\b|\b(?:the )?(?:new hire|intern|junior|trainee|part[- ]?timer|contractor)s?(?:['’]s?)? ")
_WHEN_ON = r"(?:내일|모레|글피|다음 ?(?:달|주|해|분기|학기|시즌|번|계약)|다다음 ?(?:달|주)|내년|내후년|(?:하|상)반기|연말|연초|월말|월초|주말|이따가?|나중|추후|차후|향후)"
_PUT_OFF = lazy(rf"(?P<when>{_WHEN_ON}|(?:1[0-2]|[1-9]) ?월(?: ?\d{{1,2}}일)?|{_L}? ?\d+ ?(?:일|주|달|개월|년) ?(?:뒤|후))\s*(?:부터는?|이후(?:로|에|부터)?(?:는)?)\s.*\d|(?:거|건|것은?|걸|변경은?|수정은?|인상은?|인하는?|얘기는?)\s*(?P<at>{_WHEN_ON})(?:에|으로|로)?\s*(?:다시 )?(?:하자|하죠|합시다|할게|할래|할 ?거|생각하|얘기하|이야기하|정하|결정하|보자|미루|미뤄|하는 ?(?:걸|게)|해 ?(?:줘|도 ?돼|주))|(?:변경|수정|결정|적용)?(?:은|는)?\s*(?:나중에|다음에|이따가?|추후에?)\s*(?:다시 )?(?:하자|할게|합시다|정하자|결정하자|생각해|얘기하자|바꾸자|바꿀게|바꿔도 ?돼|해도 ?돼)"
                 r"|\b(?:from|starting|beginning|effective|as of|as from) (?P<en>next (?:year|month|quarter|season|week)|tomorrow|(?:january|february|march|april|may|june|july|august|september|october|november|december)(?: \d{1,2})?|in (?:a|two|three|\d+) (?:weeks?|months?))\b.*\d|\d.{0,60}\b(?:from|starting|effective|as of) (?P<en2>next (?:year|month|quarter|season|week)|tomorrow)\b|\b(?:let['’]?s |we(?:['’]ll| can| will) )(?:do|change|decide|make|talk about|handle|leave|discuss)\b.{0,60}\b(?P<en3>tomorrow|later|next (?:week|month|year|quarter))\b")
_SURE = ((NEARLY, _NEARLY), (BOOKED, _BOOKED), (CALLED_OFF, _DROPPED), (NOT_FINAL, _NOT_FINAL), (LATER, _PUT_OFF), (ANOTHER, _ANOTHER))
_LIKELY = lazy(rf"{_L} ?(?:것|거|듯)(?:도|만)? ?(?:같|하|싶)|{_L} ?(?:수도 ?있|지도 ?(?:모르|몰)|지 ?모르|듯(?:해|하))|\b(?:is|are) (?:likely|probably going) to\b|\b(?:will|['’]ll) (?:probably|likely)\b|\b(?:probably|likely) (?:will|going to)\b")


_DAYS_OFF = lazy(r"휴일|휴무|연휴|휴가|쉬(?:어|는|고|니|기로)|쉰다|\b(?:holidays?|days? off|off work|closed)\b")   # dates a schedule passes over


def open_still(t: str) -> Said:
    """What of UNDECIDED `t` (lowercased) says so plainly that no verb beside it makes it an order for now."""
    if len(t) > 400 or not _AMOUNT.search(t):
        return Said(PLAIN, "")
    for kind, pat in _SURE:
        m = pat.search(t)
        if m and not (kind in (ANOTHER, BOOKED) and (ORDER.search(t) or _ACT.search(t) or asks(t))) and not (kind == LATER and (asks(t) and not ORDER.search(t) or _DAYS_OFF.search(t))):
            return Said(kind, next((g for g in m.groupdict().values() if g), "") if kind == LATER else "")
    if not asks(t) and _LIKELY.search(t) and not _WISH.search(t) and not ORDER.search(t):
        return Said(MAYBE, "")
    return Said(PLAIN, "")


# --- a change that waits for something ----------------------------------------------------------------------------------------------
class Waiting(NamedTuple):
    until: str    # "고객이 승인하면", as said
    then: str     # "수량 30개로 바꿔줘"


_NOT_IF = r"(?:화|측|반|라|냉|표|단|장|도|방|평|정|전|후|내|외|지|체|가|대|이|그러|이러|아니|저러|어쩌|괜찮으|괜찮으시|되시|가능하|가능하시|할 ?수 ?있으|바꾸|올리|내리|하)면"
_UNTIL_KO = (r"(?:[^\d,.?!]{2,40}?(?:(?:하|되|나|오|가|받으|들|들어오|주|지|리|기|끝나|떨어지|내리|잡히|풀리|있으|없으|좋으|나오|치|시|뜨|쓰|열리|맺으|으)면(?:은|요)?|거든|는 ?대로|은 ?대로|자마자|[한된난은온간진른친긴] ?(?:다음|뒤|후|이후)(?:에|에는)?|고 ?나(?:면|서)|(?:하|되|나|오|받)기 ?전(?:에는|까지는|까지)))")
_IF_FIRST = lazy(rf"^\W*(?:(?:그럼|그러면|만약에?|만일|혹시|일단|그리고)\s+)*(?P<until>{_UNTIL_KO})[\s,]+(?P<then>.{{3,200}})$|^\W*(?:and |then |so |ok(?:ay)?,? )*(?P<en>(?:if|when|once|after|as soon as|assuming(?: that)?|provided(?: that)?)\s+[^\d,.?!]{{4,60}}?)(?:,\s*(?:then\s+)?|\s+then\s+|\s+(?=(?:please )?(?:set|change|make|raise|lower|increase|decrease|reduce|cut|add|remove|drop|give|apply|update|take|put|bump|double|halve)\b))(?P<do>.{{4,200}})$", re.IGNORECASE)
_IF_LAST = lazy(rf"^(?P<then>.{{4,200}}?(?:줘요?|주세요|해요?|하자|할게요?|바꿔))[\s,.]+(?:단,?\s*)?(?P<until>{_UNTIL_KO})\W*$|^(?P<do>.{{4,200}}?),?\s+(?:but only\s+|only\s+)?(?P<en>(?:if|when|once|after|as soon as|provided(?: that)?|assuming(?: that)?)\s+(?:they|we|he|she|it|i|the|our|my|his|her|their|payment|approval|everyone|management|finance|legal|[a-z]+ (?:agrees?|approves?|signs?|confirms?|accepts?|pays?))\b[^\d,.?!]{{0,60}}?)\W*$", re.IGNORECASE)
_WEIGHED = lazy(r"넘|초과|이상|이하|미만|많|적으|크|작|비싸|비싼|싸|모자라|부족|남으|보다|같으|몇|얼마|\b(?:over|under|above|below|more|less|exceeds?|exceed|cheaper|higher|lower|possible|you (?:can|could|have|want|like)|that['’]?s (?:ok|okay|fine|possible)|it['’]?s (?:ok|okay|fine|possible)|all|tax|that|this|discount|vat|how|what)\b$|\b(?:over|under|above|below|more than|less than|at least|exceeds?)\b|\bif (?:possible|you|that|it['’]s ok)")
_POLITE_IF = lazy(r"^(?:만약에?\s*|혹시\s*)?(?:시간 ?(?:이 )?(?:되|나|있으)|괜찮으?(?:시)?|가능하(?:시)?|편하(?:시)?|되(?:시)?|여유 ?(?:가 )?(?:되|있으)|필요하(?:시)?|원하(?:시)?|할 ?수 ?있으(?:시)?|그렇게 ?하|이렇게 ?하|문제 ?없으|상관 ?없으|별일 ?없으|좋으(?:시)?|다 ?(?:되|하|끝나))면|^(?:계산|정리|확인)(?:이 |을 )?(?:하|되|끝나)")


def waiting(text: str) -> Optional[Waiting]:
    """The condition a change waits for and the change, when it is something only the user can say has happened:
    "고객이 승인하면 수량 30개로 바꿔줘". None for a condition on a number, which GOA judges itself, and for politeness."""
    t = " ".join(text.split())
    if len(t) > 300 or "?" in t or "？" in t:
        return None
    for pat in (_IF_FIRST, _IF_LAST):
        m = pat.match(t)
        if not m:
            continue
        until, then = (m.group("until") or m.group("en") or "").strip(), (m.group("then") or m.group("do") or "").strip()
        low = then.lower()
        if _WEIGHED.search(until.lower()) or _POLITE_IF.search(until) or re.fullmatch(_NOT_IF, until.split()[-1]) and len(until.split()) == 1 or not _wants(low) and not _ACT_BARE.search(low):
            continue
        return Waiting(until, then)
    return None


_ACT_BARE = lazy(r"(?:바꿔|바꾸|빼|넣어|넣|써|낮춰|높여|맞춰|추가|삭제|지워|올려|내려|늘려|줄여|깎아|적용|할인|변경|취소|해)\s?(?:줘|주|자|고|할게|해)|\d\S*\s*(?:으로|로)\W*$|\b(?:add|remove|drop|give|apply|take|bump|double|halve|delete)\b")
_COMES = frozenset(("arriv", "came", "clear", "through"))
_GENERIC = frozenset(("나", "되", "받", "오", "하", "떨어지", "가", "있", "들어오", "내리", "주"))   # "승인이 나면", "승인을 받으면": the noun says what happens
_PAST = {"나": "났", "오": "왔", "가": "갔", "되": "됐", "하": "했", "리": "렸", "지": "졌", "시": "셨", "치": "쳤", "기": "겼", "내": "냈", "주": "줬", "서": "섰", "이": "였", "쓰": "썼", "뜨": "떴", "추": "췄", "히": "혔", "키": "켰"}
_PASSED = "[" + "".join(chr(0xAC00 + i * 28 + 20) for i in range(399)) + "]"     # a syllable that ends in ㅆ: 했, 왔, 쳤
_HAS = lazy(rf"{_PASSED}(?:어|다|습|네|음|대|고|는데|지|죠|구)|(?:했|됐|되었|났|받았|왔|갔|끝났|들어왔|나왔|떨어졌|내려왔|풀렸|잡혔|맺었|찍었|줬|셨|마쳤|열렸|좋아졌|졌|렸|썼|완료|통과)|\b(?:has|have|just|did|is|are|was|were|came|got|went|gave|said yes|done|in|\w+ed|paid|signed|agreed|sent|arrived)\b")
_HAS_NOT = lazy(r"아직|안 ?(?:했|됐|났|받|왔|해|한|된|하)|못 ?(?:했|받|하)|지 ?않|거절|거부|반려|부결|취소|무산|실패|\b(?:not|never|yet|no)\b|n['’]t\b|\b(?:rejected|refused|declined|turned (?:it|us) down|fell through)\b")
_REFUSED = lazy(r"거절|거부|반려|부결|무산|실패|안 ?(?:하|한)(?:기로|대|다고)|\b(?:rejected|refused|declined|turned (?:it|us) down|fell through|said no)\b")
_IRREGULAR = {"pay": "paid", "come": "came", "comes": "came", "get": "got", "say": "said", "go": "went", "give": "gave", "win": "won", "send": "sent", "buy": "bought", "is": "was", "has": "had", "clear": "cleared", "sell": "sold"}
_PLAIN_EN = frozenset("if when once after as soon assuming provided that the a an our my their his her they we he she it i has have is are was were been be to on in of for this us with and gets get".split())


def _roots(until: str) -> List[str]:
    """The words of a condition that tell it from another one, without their endings."""
    low = until.lower()
    if re.search(r"[가-힣]", low):
        tail = re.sub(r"\s?(?:다음|뒤|후|이후)(?:에|에는)?$", "", low)
        if tail != low:   # "승인한 뒤에" as "승인하면"
            low = tail[:-1] + {"한": "하", "된": "되", "난": "나", "온": "오", "간": "가", "진": "지", "은": "", "친": "치"}.get(tail[-1:], tail[-1:]) + "면"
        words = [re.sub(r"(?:께서|에서|에게|한테|(?<=.)[이가은는을를의도만에])$", "", w) for w in low.split()]
        stem = re.sub(r"(?:시)?(?:으면|면|거든|는 ?대로|자마자|고 ?나|기 ?전).*$|(?: ?(?:다음|뒤|후|이후)).*$", "", low.split()[-1])
        noun = re.sub(r"(?:하|되|받|나|시키)$", "", stem) if len(stem) > 2 else stem
        rest = [w for w in words[:-1] if w not in ("만약", "만약에", "그", "좀", "최종")]
        if stem in _GENERIC and rest:
            return rest
        return rest + [noun if noun != stem else stem[:-1] + _PAST.get(stem[-1:], stem[-1:])]
    out = []
    for w in re.findall(r"[a-z]+", low):
        if w not in _PLAIN_EN:
            out.append(_IRREGULAR.get(w) or (w[:-2] if w.endswith("es") and len(w) > 4 else w[:-1] if w.endswith(("s", "e")) and len(w) > 3 else w))
    return out


def fulfils(text: str, until: str) -> Optional[bool]:
    """Whether `text` says that what `until` names has happened (True), will not happen (False), or neither (None)."""
    t = " ".join(text.lower().split())
    if len(t) > 80 or asks(t) and not t.endswith((".", "!")) or not t:
        return None
    roots = _roots(until)
    said = [r for r in roots if r and r in t]
    english = not re.search(r"[가-힣]", until)
    if not said or roots[-1] not in said and not (english and (len(said) > 1 or roots[-1] in _COMES and re.search(r"\b(?:came|arrived|cleared|in|here|through)\b", t))):
        return None
    if _REFUSED.search(t):
        return False
    if _HAS_NOT.search(t) or not _HAS.search(t) and not re.search(r"(?:완료|통과|확정|오케이|ok|done)\W*$", t) or IF_KO.search(t) or IF_EN.search(t):
        return None
    return True


def undecided(t: str) -> Said:
    """Whether `t` (lowercased) tells a value that is not decided: called off, believed, possible, of a later time, allowed."""
    plain = open_still(t)
    if plain.kind:
        return plain
    if asks(t) and not t.rstrip().endswith("."):
        return Said(PLAIN, "")
    if ORDER.search(t) or _ACT.search(t):
        return Said(PLAIN, "")
    for kind, pat in ((CALLED_OFF, _CALLED_OFF), (MISTAKEN, _MISTAKEN), (MAYBE, _MAYBE), (LATER, _LATER), (ALLOWED, _ALLOWED)):
        m = pat.search(t)
        if m:
            return Said(kind, next((g for g in m.groupdict().values() if g), "") if kind == LATER else "")
    return Said(PLAIN, "")


def judge(text: str) -> Said:
    """What `text` says as a whole."""
    t = text.lower().strip()
    if _AMOUNT.search(t) and wavers(t):
        return Said(OPINION, "")
    if len(t) <= 1000 and _AMOUNT.search(t):
        said = undecided(t)
        if said.kind:
            return said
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


_BELIEVED = lazy(r"^(?P<head>.{0,80}?)(?:인|는|은|ㄴ|된|한|던|일) ?줄(?:로|만)? ?(?:알았|착각했|생각했)는데[\s,]+|^(?:oh |sorry,? )?(?:i|we) (?:thought|assumed|believed)\b[^.;]{0,60}?(?:,? but|;)\s+", re.IGNORECASE)


def believed(text: str) -> str:
    """The part of `text` that only tells what was believed before the rest corrects it: "30개인 줄 알았는데 " of
    "수량이 30개인 줄 알았는데 25개더라, 25개로 바꿔줘"; "" when there is none."""
    m = _BELIEVED.match(text) if len(text) <= 400 else None
    return m.group() if m and _AMOUNT.search(m.group().lower()) and _wants(text[m.end():].lower()) else ""


def clauses(text: str) -> List[str]:
    """The sentences of `text`."""
    return [c for c in _CLAUSE.split(text) if c and c.strip()] if len(text) <= 1000 else [text]


# --- politeness ------------------------------------------------------------------------------------------------------------------
_POLITE = lazy(r"^\s*(?:(?:아|어|저기요?|자|음|앗|아이고|정말|매번|자꾸|계속|여러 ?번|바쁘신데)[\s,]+)*(?:(?:미안|죄송)(?:한데요?|하지만|합니다만?|해요|해|하네요|스럽지만)|번거로?(?:우시|롭)겠지만|바쁘(?:시|신)겠?지만|실례지만|실례합니다만?|수고 ?많으십니다|귀찮(?:으시)?겠지만|괜찮(?:으시)?다면|괜찮(?:으시)?면|가능하(?:시)?(?:다)?면)[\s,.]+(?=\S)"
                r"|^\s*(?:(?:oh|ah|um|uh)[\s,]+)*(?:(?:so |really |very )?sorry(?: about (?:this|that)| to (?:bother|ask)(?: you)?(?: again)?| again)?|(?:my )?apologies|excuse me|pardon me|if you don['’]?t mind|if it['’]?s (?:ok|okay|not too much trouble)|when you have a (?:moment|minute|sec(?:ond)?))[\s,.]+(?:but[\s,]+)?(?=\S)", re.IGNORECASE)


def without_courtesy(text: str) -> str:
    """`text` without the apology or polite opening before what it asks for."""
    m = _POLITE.match(text) if len(text) < 600 else None
    return text[m.end():] if m else text


__all__ = ["ANOTHER", "BOOKED", "NEARLY", "NOT_FINAL", "Waiting", "fulfils", "open_still", "waiting", "without_courtesy", "ALLOWED", "CALLED_OFF", "LATER", "MAYBE", "MISTAKEN", "UNDECIDED", "believed", "undecided", "HEARD", "IF_EN", "IF_KO", "OPINION", "ORDER", "PLAIN", "SUPPOSED", "Said", "asks", "clauses", "judge", "supposes", "wavers"]
