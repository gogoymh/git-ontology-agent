"""What of a change could not be read: a value is stored only when every word beside it is one GOA knows.

    수량 30개로 바꿔줘         a name, a value and a verb: stored
    수량 30개 카톨했어         "카톨했어" is no word GOA knows: nothing is stored, and the answer names the word

`guard` stands where every correction is committed, whoever read it and with or without a model, right before the first claim
is written. It holds the words that are KNOWN, never the ones to keep out: a word nobody listed holds the value back. What was
read is offered in the same answer (see goa.offers), so "응" is all it takes. The names a message gives to something (a new item,
the text of a to-do) are in the claims themselves and need no list."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Iterable, List, Optional, Sequence

from . import i18n, inquiry, log, notes, offers
from .intake import Message, whole
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer
    from .ontology import Claim, State

_log = log.get("unread")
waiting, whatif = later("waiting"), later("whatif")
MAX_CHARS = 400          # a longer message is read by its headings and lines, not word by word

# --- Korean --------------------------------------------------------------------------------------------------------------------
_UNITS = (r"(?:개월|개|p|원|명|분|일간|일|월|년|주일|주|시간|시|초|달|퍼센트|프로|포인트|%p?|배|대|장|권|병|잔|박스|상자|세트|벌|켤레|자루|통|팩|봉지|건|표|점|판|단|줄|마리|그루|캔|포기|송이|회|차|번째|번|"
          r"리터|킬로(?:미터|그램)?|그램|미터|키로|kg|km|cm|mm|kwh|g|m|l|평|인분|인|곳|세|박|배수|학점|할|푼|달러|엔|유로|위안|k)")
_JOSA = (r"(?:으로부터|로부터|에서부터|에서는|에서도|에서만|에서|에게|한테|까지만|까지는|까지도|까지|부터는|부터|만큼만|만큼은|만큼|보다는|보다|처럼|이랑은|이랑|랑은|랑|하고|이나|나|으로는|으로만|으로도|으로|로는|로만|로도|로|"
         r"에는|에만|에도|에|엔|은|는|이|가|을|를|도|만|의|과|와|씩만|씩은|씩|마다|당|짜리로|짜리|정도로|정도만|정도|쯤|대로|이라도|라도|밖에|이든|든)")
_BE = (r"(?:이었습니다|이었어요|이었어|이었는데|이었네요?|였습니다|였어요|였어|였는데|였네요?|였으면|입니다만|입니다|입니당|이에요|예요|에요|이예요|이야|야|이요|요|이고요|이고|고요|인데요|인데|이라서|라서|이라고|라고|이라|"
       r"이네요?|네요?|이죠|죠|이지|지|임|이니까|니까|이면|면|인|이거든요?|거든요?|이래요|이래|이다|다|이래도|이더라|더라)")
_TAIL = rf"(?:{_JOSA}|{_BE}){{0,3}}"
# the start of a verb a change is told with; whatever ending follows, its meaning is that of the verb
_VERBS = (r"(?:바꿔|바꾸|바꿨|바꿀|바꾼|바꿈|바뀌|바뀐|바뀔|바껴|바꼈|바뀜|변경|수정|정정|고쳐|고치|고칠|고친|고침|올려|올리|올릴|올렸|올랐|올라|오른|오르|인상|인하|내려|내리|내릴|내렸|낮춰|낮추|낮출|낮췄|높여|높이|높일|높였|늘려|늘리|늘릴|늘렸|늘었|늘어|늘여|늘이|늘고|줄여|줄이|줄일|줄였|줄었|줄어|"
          r"맞춰|맞추|맞출|맞췄|추가|삭제|제거|제외|적용|반영|설정|조정|조절|입력|기입|기재|갱신|업데이트|취소|철회|확정|결정|할인|깎아|깎|깍아|깎은|받아|받을|받자|받고|받았|받으|받는|보내|넣어|넣고|넣자|넣을|넣었|넣으|넣되|들어가|들어갈|들어간|들어왔|들어오|들어온|들여|나갔|나가|나간|나감|"
          r"잡아|잡고|잡자|잡았|정해|정하|정했|옮겨|옮기|옮겼|미뤄|미루|미뤘|당겨|당기|당겼|늦춰|늦추|늦췄|늦어졌|늦어져|늦어지|밀렸|밀려|앞당|연기|지연|걸렸|걸려|걸린|끝나|끝났|끝내|끝냈|시작|종료|완료|마쳤|마치|진행|처리|계산|산정|책정|환산|부탁|지워|지우|지운|없애|없앴|없던|비우|비워|버렸|버리|버려|"
          r"팔았|팔고|팔아|팔려|팔렸|팔린|판매|출고|입고|출하|구매|구입|매입|샀는|썼는|사용|소진|소모|주문|납품|반품|환불|폐기|먹었|먹어|먹고|마셨|마시|상했|상해|깨졌|깨져|깨뜨|썩었|썩어|선물|기부|나눔|들여오|들여왔|늘어나|늘어났|바꿔줄|잃어|분실|채웠|채워|보충|도착|더하|더해|더한|보태|합쳐|합치|나눠|나누|나눴|빼주|빼고|빼자|빼줘|뺐|제하|덜어|덜고|곱해|"
          r"되돌려|되돌리|돌려|돌리|복구|원복|원상|올림|내림|반올림|버림|절사|유지|놔두|내버려|만들|작성|준비|써줘|써주|써 ?|냈어|냈고|냈는|냈습|냈네|냈다|내줘|내주|내고|냄|결제|지불|지출|탔어|탔고|탔는|타고|갔어|갔고|긁었|긋|예상|생겼|생기|남겨|남기|남긴|남는|남은|남았|쉬자|쉬어|쉬고|쉰|쉬는|"
          r"뛰었|일했|근무|해지|구독|가입|이용|연동|따라가|비싸|비싼|싸게|싸고|싼|저렴|높은|높게|낮은|낮게|많이|많게|많은|적게|적은|크게|작게|늦게|늦은|일찍|빨리|빠르게|같게|같은|똑같이|똑같게|똑같은|동일|비슷하게 ?맞|서비스|무료|공짜|덤으로|에누리|세일|"
          r"해줘|해주|해줄|해라|해봐|해서|했어|했는|했고|했습|했네|했다|했음|했으|하자|하고|하는|하기|하면|하려|하지만|하시|하겠|하죠|합시|합니|할게|할래|할까|할거|할 ?거|할지|하니|한다|드려|드리|드릴|됐어|됐고|됐는|됐습|됐네|됐다|됐음|되었|되고|되는|되게|돼서|됩니|된거|된 ?거|돼요|"
          r"원하|원한|원해|원했|필요|좋겠|좋아|좋을|가자|갑시|가죠|갈게|가주|가줘|가요|보여|알려|말해|주세|주시|주실|주고|줄래|줄게|줬어|줬고|줬으|달래|달라|달랍|주라|줄이|있어|있고|있는|있음|있습|없어|없고|없이|없는|없음|없습|놔줘|둬줘|두자|두고|놓고|기억|확정|결정|맞습|맞아|맞는|맞을|맞고|맞지|같아|같은데|같습|같다|같네|적었|적어|적은|말했|말한|말씀|써버|들어갔|낮아|높아|내려갔|올라갔|잃|고장|파손|훼손|망가|부족|모자라|갖다|통일|뽑아|협의|협상|합의|부서|찢어|터졌|상담|논의|의논|상의|요청|승인|허락|나왔|나온|가져|갖고|사왔|사오|주워|얻었|얻어|찾았|찾은|빌려|갚았|바람|드렸|드린|모아|모았|들었|들어|결재|체결|계약|양보|교환|교체|대체|환산|재계산|다운|업시|세팅|셋팅|픽스|컨펌|오더|캔슬|오케이|오키|가능|괜찮|나을|나은|낫겠|충분|적당|딱맞|알겠|알았|봐줘|봐주|바랍|바라|바래|고맙|감사|부탁)")
_SHORT = r"(?:해|하|했|할|한|함|됐|되|돼|된|될|됨|줘|주|줄|줬|준|받|사|산|샀|살|팔|판|써|쓰|썼|쓴|쓸|넣|빼|뺀|뺄|냈|내|낸|갈|가|갔|간|와|왔|온|올|둬|두|둘|둔|놔|놓|있|없|잡|타|탔|탄|나|났|난|늘|줄|깎)"
_ENDS = r"(?:[어아요고자서며면니네지죠줘주시세라래다습을를게겠었았는은던데대까봐드려되기음렴구군도만버린릴야했둬놔셔셨십으신실해하쥬용욤염됐된될돼와왔올진질졌져길긴건거걸것같곤든듯로부탁좀낼냈볼보본봤달랬났난날나싶있없말썼쓰써싹치쳐히합됩냐노재뒀둘두먹놨십갔가간갈겁예이니다줄준줬받럽할한함인일임중낌싼]|드립|바랍|해드|버렸|버려){0,9}"
# nouns of the work every list or quote has, whatever its own names are
_NOUNS = (r"(?:값|금액|가격|단가|단위|수량|갯수|개수|숫자|비용|총액|총합|합계|총계|총 ?금액|견적서?|항목|품목|물건|물품|상품|제품|간식|커피|건|거|것|걸|게|건|부분|쪽|안|내용|조건|기준|원래|처음|기존|기본|정가|제값|원가|이전|이후|이상|이하|초과분?|초과|미만|나머지|전체|전부|모두|모든|일괄|각각|각|개당|연장|비|마진|마진율|이익|이익률|판매가|연봉|월급|작업|계산|서|하나당|단위당|인당|매달|매월|매주|매일|매년|"
          r"고객사?|고객님|손님|거래처|클라이언트|업체|상대방|본사|사장님?|대표님?|팀장님?|부장님?|과장님?|상사|선생님|옆집|이웃|친구|동료|가족|부모님|동생|엄마|아빠|직원|팀원|팀|회사|우리|저희|제가|내가|나|저|본인|너|이번|지난번|다음|요청|주문|변동|변경사항|수정사항|정정|할인|할인율|할인가|세일|세금|부가세|부가세율|세율|별도|포함|제외|면세|영세율|비과세|과세|배송비?|운임|운반비|설치비|출장비|추가금|"
          r"오늘|어제|그제|그저께|방금|아까|지금|현재|내일|모레|아침|점심|저녁|오전|오후|새벽|밤|주말|평일|공휴일|휴일|월요일|화요일|수요일|목요일|금요일|토요일|일요일|월|화|수|목|금|토|일|하루|이틀|사흘|나흘|닷새|엿새|일주일|보름|한달|반나절|기간|날짜|날|시작일|종료일|마감일?|일정|단계|순서|차례|동시|목록|리스트|표|"
          r"절반|반값|반|두배|배로|하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열|스물|서른|마흔|쉰|예순|일흔|여든|아흔|백|천|만|억|한|두|세|네|첫|첫째|둘째|셋째|번째|최종|최신|최초|마지막|평균|총|약|돈|비율|정도|수|수치|값들|이유|사정|실수|오타|착오|결과|상태|계획|재고|인원|사람|여유분?|예산|한도|의|중|끝|뒤|앞|위|아래|사이|서로|둘다|항상|늘|표시|단품|묶음|세트|몫|품질|회의|때|원자재|원재료|자재|자재비|인건비|물가|환율|시세|시장|협상|매장|창고|공장|가게|마트|온라인|학교|집|현장|출근|퇴근|행사|이벤트|프로모션|담당자|직원|아르바이트|알바|신입|부서|영업팀|재무팀|구매팀|회계팀|주말|불량|불량품|하자|파본|샘플|견본|증정|사은품|선물|기념품|선착순|단골|회원|신규|추가분|차액|잔액|잔금|선금|계약금|계약|오늘자|금주|차주|당일|익일|정오|자정|그때|요즘|최근|올해|내년|작년|상반기|하반기|분기|월말|월초|연말|연초|율|%?p)")
_FILL = (r"(?:그걸로|이걸로|아이고|아이쿠|에구|헐|잘못|새로|고고|새로이|방금전에?|당분간|어차피|어쨌든|아무튼|아무래도|그나저나|정확히|확실히|무조건|오직|단지|겨우|고작|무려|거의|대략|대충|각자|차라리|이왕이면|웬만하면|최대한|최소한|계속|자꾸|매번|자주|가끔|조만간|곧|금방|막|아예|완전|완전히|특별히|급하게|천천히|여전히|처음부터|저번에|지난번에|이번에|이참에|나중에|아|어|음+|흠+|앗|엇|오|와|네+|오케이|오키|넵|넹|응+|예|옙|아니|아뇨|아니다|아니야|아냐|아니라|아닌|아니고|말고|맞다|맞아요?|참|아참|자|저기요?|있잖아|근데|그런데|그러나|하지만|그래서|그래|그래요|그러니까|그니까|그럼|그러면|그리고|그리구|또|또한|또는|및|혹은|혹시|일단|우선|먼저|이제|그냥|걍|좀|조금|살짝|다시|다시금|바로|즉시|빨리|얼른|당장|"
          r"잠깐만?|잠시만?|미안|미안한데|미안해요?|미안하지만|죄송|죄송한데요?|죄송해요|죄송합니다만?|죄송하지만|실례지만|번거롭겠지만|번거로우시겠지만|바쁘시겠지만|수고|수고하세요|수고하십니다|안녕|안녕하세요|안녕하십니까|고마워요?|땡큐|플리즈|제발|꼭|반드시|아마|진짜|정말|정말로|사실|사실은|실제로|실은|생각해보니|생각해보니까|알고보니|다|더|덜|또다시|한번|한번만|한 ?번|"
          r"그대로|이대로|그렇게|이렇게|저렇게|그걸|그거|그건|그게|그것|이걸|이거|이건|이게|이것|저거|저건|요거|요건|여기|여기서|거기|거기서|그|이|저|요|제일|가장|맨|대신|대신에|말고는|추가로|따로|같이|함께|모조리|싹|몽땅|전혀|아직|이미|벌써|드디어|결국|역시|만약|만일|아니면|항상|언제나|몇|얼마나?|가능하면|가능하시면|되도록|괜찮으면|괜찮으시면|시간 ?되면|될까요|"
          r"작년처럼|평소처럼|예전처럼|전처럼|라고|이라고|라는|이라는|때문에|덕분에|위해|위해서|통해|통해서|대해|대해서|관해|관련|관련해서|기준으로|요청으로|만에|안에|동안|중에서?|가운데|외에|이외에)")
_KO = lazy(rf"·*(?:{_UNITS})?{_TAIL}|·*(?:{_NOUNS}{_TAIL}){{1,3}}|·*{_VERBS}{_ENDS}|·*{_SHORT}{_ENDS}|{_FILL}(?:요|은|는|도|만|이|가|을|를|의)?")
_KO_SAY = lazy(rf"(?:{_NOUNS}|{_FILL})(?:{_VERBS}|{_SHORT}){_ENDS}")      # "부가세빼고": two known words written as one
# --- numbers -------------------------------------------------------------------------------------------------------------------
_NUMBER = lazy(r"\d{4}-\d{2}-\d{2}|[₩$€]?\d[\d,.]*(?:\s?(?:천만|백만|십만|천|백|십|만|억)){0,3}(?![가-힣]{0,1}[가-힣]*쨰)|(?<![가-힣])[일이삼사오육칠팔구십백천만억]{1,10}(?=\s?(?:원|개|명|일|년|월|시간|퍼센트|프로|%|만|천|·|으로|로|\s|$))"
               r"|(?<![가-힣])(?:열|스물|서른|마흔|쉰|예순|일흔|여든|아흔)(?:하나|한|둘|두|셋|세|넷|네|다섯|여섯|일곱|여덟|아홉)?(?=\s?(?:개|명|시간|대|장|병|권|건|살|번|\s|$))"
               r"|(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(?=(?:개|명|배|달|시간|대|장|병|권|건|번|잔|줄|주|박스|세트|표)(?![가-힣]{3}))")
_WORDS = lazy(r"·*[가-힣]+|·*[a-z]+(?:['’][a-z]+)?|·+")
# --- English -------------------------------------------------------------------------------------------------------------------
_EN = frozenset("""
undo undid redo redid reapply re-apply
a an the this that these those it its it's it’s they them their there he him his she her we us our you your i me my mine i'll i’ll i'd i’d i'm i’m we'll we’ll we'd we’d let's let’s lets let who which what that's that’s there's one's
and or but so then than also too plus with without for of on in at to from by per as into onto up down off out over under about around after before again back away instead rather only just even still now today yesterday tomorrow already later earlier sooner
please thanks thank kindly sorry oh ok okay yes yeah yep no nope not hi hello hey well actually wait right sure fine great good perfect hmm um uh oops pls btw anyway maybe
change changed changes changing set make made makes making update updated updating put raise raised raising increase increased lower lowered reduce reduced decrease decreased cut cuts add added adds adding remove removed removing drop dropped delete deleted take takes took taken taking off bump bumped knock knocked switch switched swap move moved correct corrected fix fixed adjust adjusted replace replaced apply applied use used using keep kept have has had having give gave given gives get gets got getting go goes going went come came comes do does did done doing be is are was were been being am will would can could should shall must may need needs needed want wants wanted like likes would've
order ordered orders ordering sell sold selling buy bought buying ship shipped shipping receive received return returned returns arrive arrived restock restocked throw threw thrown lose lost break broke broken spend spent pay paid pays charge charged cost costs costing waive waived skip skipped include included includes including exclude excluded excluding cancel cancelled canceled undo revert reset restore start started starts begin begins began finish finished finishes end ends ended slip slipped delay delayed push pushed postpone postponed extend extended take work worked works round rounded rounding double doubled doubles triple tripled halve halved half split
quantity quantities qty unit units piece pieces pcs item items line lines product products thing things price prices priced pricing cost amount amounts total totals sum subtotal quote quotes invoice estimate discount discounts rate rates tax vat fee fees percent percentage point points number numbers count value values number's figure list order won krw dollar dollars usd buck bucks euro euros yen
each every all everything both any some more less fewer extra another other others rest remaining additional further same equal most least cheapest cheaper expensive higher high low first second third fourth fifth last next previous original originally regular normal full free flat new final exact exactly max min
one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million dozen once twice times time quarter thirds quarters
customer customers client clients buyer boss manager company team user guest guests people person persons side
day days week weeks month months year years hour hours minute minutes am pm monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december weekend weekends holiday holidays off date dates
said says say told tell asked ask asks agreed decided decide decides mean meant means think thought know see show look because since if when while how much many long upon
way bit little lot much place top bottom front side box boxes set sets bottle bottles bag bags pack packs kg km g m cm mm kwh k gpa ppl x apiece altogether total's scratch never mind default standard whole entire together separately separate currently current later on's s t d re ve ll b r possible keeping unchanged always parallel run simultaneously between margin else minimum maximum orange expenses cap run p redacted secret mistake mistakes wrong bring brings brought damaged damage defective faulty missing found morning evening afternoon tonight night should've would've could've shouldn't wouldn't couldn't don't doesn't didn't won't can't isn't wasn't aren't weren't haven't hasn't there're
typo misread mistyped miscounted meeting negotiated negotiation agreement deal offer offered offers special promo promotion sale markup bulk stock inventory warehouse store shop market supplier supplier's vendor staff colleague friend family everyone somebody someone nobody anything nothing something revise revised revision amend amended edit edited tweak shave trim trimmed boost lift hike slash plus minus till until exactly roughly approximately almost nearly per definitely probably certainly simply quickly directly immediately finally eventually unfortunately luckily honestly basically hold stay stays leave left stick sticking happen happened became become turn turned turns grew grown fell fallen rose risen climbed doubled went gone buying bringing putting doing using giving selling ordering wanting needing asking telling saying think thinking guess suppose hope sounds looks seems feels works fine okay alright cool awesome cheers ta appreciated appreciate much ever along others' both neither either whichever whatever against among within throughout during due according based agreed-upon accepted accept confirmed confirm approve approved approves final finalize finalise finalized fixed settle settled lock locked
""".split())


# --- what-ifs -------------------------------------------------------------------------------------------------------------------
# A change may come with who asked for it and why ("고객이 30개로 바꿔 달래"): the number is still a value of the work. In a
# what-if the same words say whose number it is ("고객이 30개 가지면?"), so they are not known there.
_ELSEWHERE = frozenset("""고객사? 고객님 손님 거래처 클라이언트 업체 상대방 본사 사장님? 대표님? 팀장님? 부장님? 과장님? 상사 선생님 옆집 이웃 친구 동료 가족 부모님 동생 엄마 아빠 직원 팀원 팀 회사 월급 연봉
인건비 물가 환율 시세 시장 협상 매장 창고 공장 가게 마트 온라인 학교 집 현장 출근 퇴근 담당자 아르바이트 알바 신입 부서 영업팀 재무팀 구매팀 회계팀 단골 회원 간식 회의 원자재 원재료 자재 자재비 세 커피 품질
어제 그제 그저께 작년 내년 차주 익일 요즘 최근 때 그때 상반기 하반기 분기 월말 월초 연말 연초 아침 점심 저녁 오전 오후 새벽 밤 출장비 설치비 운임 운반비 세금 이유 사정 계약금 선금 잔금 행사 이벤트 마감일? 휴일 공휴일 자 도""".split())
_LATE = frozenset("늦게 늦은 늦어졌 늦어져 늦어지 쉬자 쉬어 쉬고 쉰 쉬는 근무 일했 상담 논의 의논 계약 상했 상해 연기 지연 밀렸 밀려 잡아 이용".split())
_IF_VERBS = (r"(?:늘면|줄면|오르면|내리면|빠지|빌리|갚|갚으|불량|파손|반품|깨지|망가|고장|부서|뛰|떨어|붙|붙으|구독|공제|선납|무이자|구매|시키|시킬|더하|곱하|채우|벌|벌면|드|오|들면|걸리|걸릴|모으|모을|대출|일하|납입|남을|주문|포함|적용|취소|끝낼|줄어들|늘어나|남|넘|들어가|들어갈)")
_JOIN = lazy(r"[^\s·\W]*·[^\s,.?!]*|[가-힣]+|[a-z]+(?:['’][a-z]+)?")


def _known_if() -> Any:
    global _IF
    if _IF is None:
        nouns = [w for w in _NOUNS[3:-1].split("|") if w not in _ELSEWHERE]
        long_, one = "|".join(w for w in nouns if len(w) > 1), "|".join(w for w in nouns if len(w) == 1)
        verbs = "|".join(w for w in _VERBS[3:-1].split("|") if w not in _LATE)
        _IF = re.compile(rf"·*(?:{_UNITS})?{_TAIL}|·*(?:(?:{long_}){_TAIL}){{1,3}}|·*(?:{one}){_TAIL}|·*(?:{verbs}|{_IF_VERBS}){_ENDS}|·*{_SHORT}{_ENDS}|{_FILL}(?:요|은|는|도|만|이|가|을|를|의)?"
                         rf"|(?:(?:{long_})|{_FILL})(?:{verbs}|{_SHORT}){_ENDS}|[그이저]러면|그러면은|만약에|얼마[가-힣]{{0,4}}|몇|어떻게|언제|며칠[가-힣]{{0,3}}|뭐가?|어때요?|누가|씩|총|경우|{_ASKS_KO}|·*(?:{_UNITS})?(?:이?고|이서|끼리|이?라면|이?었으면)(?:도|는)?|연속")
    return _IF


_IF: Any = None
_ASKS_KO = r"(?:될까|되나|되지|되죠|될지|돼|될|나와|나오|드나|들어|드는지|나올까|일까|일지|인가|이득|이익|손해|유리|나아|낫)[가-힣]{0,4}"
_ELSEWHERE_EN = frozenset("""customer customers client clients buyer boss manager company team user supplier supplier's vendor staff colleague friend family store shop market warehouse meeting meetings orange he him his she her their someone somebody nobody everyone everybody
yesterday sale markup deposit morning evening afternoon tonight night person's side last mistake agreement negotiation""".split())
_IF_EN = frozenset("""if happens happen would're suppose assume supposing assuming defective broken borrow borrowed borrowing show skip lose lost sell off instead overall altogether chairs order pays term early prepay defects much we're isn't earn earns earned hire""".split())


def strangers(text: str, names: Iterable[str]) -> List[str]:
    """The words of a what-if, as they were said, that neither name anything of the work nor tell a value of it."""
    t = text.lower()
    for w in sorted({x for x in names if x}, key=lambda x: (-len(x), x)):
        one = w[:-1] if w.isascii() and len(w) > 3 and w.endswith("s") else w
        if one not in t:
            continue
        pat = rf"(?<![a-z]){re.escape(one)}(?:e?s)?(?![a-z])" if w.isascii() else rf"(?<![가-힣·]){re.escape(w)}" + ("" if len(w) > 1 else rf"(?={_JOSA}?(?![가-힣]))")
        t = re.sub(pat, lambda m: "·" * len(m.group()), t)
    t = _NUMBER.sub(lambda m: "·" * len(m.group()), t)
    out: List[str] = []
    for m in _JOIN.finditer(t):
        w = m.group()
        if not re.search(r"[^\W\d_]", w.replace("·", "")):   # "%", "/"
            continue
        if re.search("[가-힣]", w):
            known = len(w) <= 24 and _known_if().fullmatch(w)
        else:
            plain = w.strip("·")
            known = plain in _IF_EN or plain in _EN and plain not in _ELSEWHERE_EN or re.fullmatch(r"·+[a-z]{1,2}", w)
        if not known:
            out.append(text[m.start():m.end()])
    return list(dict.fromkeys(out))


def _names(skill: Any, state: "State") -> List[str]:
    """What the work itself calls its parts: its items, inputs, results, and the words that ask for it."""
    out: List[str] = [str(x) for _, x in getattr(skill, "items", ()) or ()]
    for i in getattr(skill, "inputs", ()) or ():
        lab = i.get("label")
        out += [*(lab.values() if isinstance(lab, dict) else [lab]), *i.get("keywords", ()), *i.get("units", ())]
        for k in ("options", "option_names"):
            for v in (i.get(k) or {}).values() if isinstance(i.get(k), dict) else ():
                out += [str(x) for x in (v.values() if isinstance(v, dict) else v if isinstance(v, list) else [v])]
    out += [*getattr(skill, "triggers", ()), getattr(skill, "kind_title", "") or ""]
    out += [n for cid in getattr(skill, "work", ()) for n in skill.names(cid)]
    out += [w for w in f"{getattr(skill, 'kind_title', '') or ''} {skill.title_on('', state)}".split() if len(w) > 1]
    out += [str(c.value) for c in state if c.id.startswith("name.") and c.value]
    return [str(x).lower() for x in out if x]


def left(text: str, names: Iterable[str]) -> List[str]:
    """The words of `text` that are neither one of `names`, a number, nor a word a change is told with."""
    if len(text) > MAX_CHARS:
        return []
    t = " ".join(re.sub(r"\[[A-Z_]+\]", " ", text).lower().split())
    for w in sorted({x for x in names if x}, key=lambda x: (-len(x), x)):
        one = w[:-1] if w.isascii() and len(w) > 3 and w.endswith("s") else w
        if one not in t:
            continue
        if w.isascii():
            t = re.sub(rf"(?<![a-z]){re.escape(one)}(?:e?s)?(?![a-z])", "·", t)
        elif len(w) > 1:
            t = re.sub(rf"(?<![가-힣]){re.escape(w)}" if len(w) < 3 else re.escape(w), "·", t)
        else:
            t = re.sub(rf"(?<![가-힣]){re.escape(w)}(?={_JOSA}?(?![가-힣]))", "·", t)
    t = _NUMBER.sub("·", t)
    out: List[str] = []
    for m in _WORDS.finditer(t):
        w = m.group()
        if not w.strip("·") or (len(w) <= 24 and (_KO.fullmatch(w) or _KO_SAY.fullmatch(w)) if re.search("[가-힣]", w) else w.strip("·") in _EN or bool(re.fullmatch(r"·+[a-z]{1,2}", w))):
            continue
        out.append(w.strip("·"))
    return list(dict.fromkeys(out))


# --- before a correction is committed ---------------------------------------------------------------------------------------------
_TOLD = lazy(r"^[^\d·]{1,30}?(?:은|는|이|가)\s[^\d·]{1,40}(?:야|입니다|이에요|예요|이다|이고|임)$|^(?:the |our |my )?[a-z ]{2,30} is [a-z ]{2,40}$")


def words(a: "Agent", skill: Any, state: "State", claims: Sequence["Claim"], text: str) -> List[str]:
    """What of `text` nobody could read, when `claims` are what was read out of it."""
    from . import facts, together
    names = _names(skill, state)
    for j in a._jobs():
        if j.skill is not skill:
            names += _names(j.skill, j.state)
    for c in claims:   # what the message itself gives a name to
        names += [x.lower() for x in (c.label or "", *(re.split(r", ", c.value) if isinstance(c.value, str) else ()))]
        if c.label:
            names += c.label.lower().split()
    if isinstance(skill, SpecSkill):
        names += [text[start:end].lower() for start, end in skill.read_within(text)]
        names += list(skill.part_names())
    out: List[str] = []
    for part in together.split(str(text)):
        got = left(part, names)
        if got and not (_TOLD.match(part.lower().strip(" .!~")) or not re.search(r"\d", part) and all(facts.told(part))):
            out += got
    return list(dict.fromkeys(out))


def guard(a: "Agent", skill: Any, state: "State", claims: Sequence["Claim"], text: str, n: int, ref: str, undo: Any = None) -> Optional[List["Answer"]]:
    """The answer that holds a correction back because a word beside it could not be read; None when all of it was."""
    if getattr(a._now, "waits", False):
        waiting.stop(a, skill, claims, words(a, skill, state, claims, text) if isinstance(skill, SpecSkill) else ())
    asked = whatif.weighed(a, skill, state, claims, text, n, ref) if undo is None else None
    if asked is not None:
        return asked
    if undo is not None or not claims or getattr(a._now, "all_read", False) or not isinstance(skill, SpecSkill) or not a.offline:
        return None
    strange = words(a, skill, state, claims, text)
    if not strange:
        return None
    say = inquiry._Words(a.lang)
    rows = [(c.label or skill.label(c.id), say.value(skill, c.id, c.value)) for c in claims
            if c.id in getattr(skill, "_items", {}) and not isinstance(c.value, str) and c.value is not None]
    plain = len(rows) == len(claims) and all(type(c.value) in (int, float, bool) for c in claims)
    extra = {"Unread": json.dumps(str(text), ensure_ascii=False)}
    if plain:
        offers.put(skill.name, ref, [(c.id, c.value) for c in claims])
    _log.info("req.%d is held back: %s not read, %s would change", n, strange, [c.id for c in claims])
    return notes.tell(a, text, n, "unread", held(strange, rows, say), ref, **extra)


def hold(a: "Agent", text: str, n: int, strange: Sequence[str], would: str, instead: str) -> List["Answer"]:
    """The same for a message that changes no value of a work: `would` is what it seems to ask, `instead` the plain message "응" stands for."""
    say = inquiry._Words(a.lang)
    said = ", ".join(f"‘{w}’" if say.ko else f"“{w}”" for w in strange[:3])
    _log.info("req.%d is held back: %s not read", n, strange)
    return notes.tell(a, text, n, "unread", say(f"{said}{i18n.josa(strange[:3][-1], '을/를')[len(strange[:3][-1]):]} 읽지 못해 아무것도 바꾸지 않았습니다. {would} ‘응’이라고 답해 주세요.",
                                                f"I could not read {said}, so I changed nothing. {would} just say “yes”."), Unread=json.dumps(instead, ensure_ascii=False))


def held(strange: Sequence[str], rows: Sequence[Any], say: "inquiry._Words") -> str:
    """The one answer to a message with a word nobody knows: the word, what stays, and how to have it done after all."""
    said = ", ".join(f"‘{w}’" for w in strange[:3])
    if say.ko:
        to = i18n.josa(strange[:3][-1], "을/를")[len(strange[:3][-1]):]
        if len(rows) == 1:
            return f"{said}{to} 읽지 못해 {i18n.josa(rows[0][0], '을/를')} 바꾸지 않았습니다. {i18n.josa(rows[0][1], '으로/로')} 바꾸려면 ‘응’이라고 답해 주세요."
        what = ", ".join(f"{k} {v}" for k, v in rows[:4])
        return f"{said}{to} 읽지 못해 아무것도 바꾸지 않았습니다. " + (f"{i18n.josa(what, '으로/로')} 바꾸려면" if what else "말씀하신 나머지를 그대로 반영하려면") + " ‘응’이라고 답해 주세요."
    said = ", ".join(f"“{w}”" for w in strange[:3])
    if len(rows) == 1:
        return f"I could not read {said}, so I left the {rows[0][0]} as it is. To change it to {rows[0][1]}, just say “yes”."
    what = i18n.join([f"{k} {v}" for k, v in rows[:4]], "en")
    return f"I could not read {said}, so I changed nothing. " + (f"To set {what}, just say “yes”." if what else "To do the rest of what you said, just say “yes”.")


_YES = lazy(r"^\W*(?:(?:응+|어+|네+|오케이|오키|넵|넹|예|옙|그래요?|좋아요?|맞아요?|맞습니다|ㅇㅇ|ㅇㅋ|오케이|오키|그렇게|그대로|바꿔|반영해|적용해|해|진행해)(?:\s?(?:줘요?|주세요|줄래요?))?[\s,.!~]*){1,4}\W*$"
            r"|^\W*(?:(?:yes|yeah|yep|yup|ok(?:ay)?|sure|right|correct|please|do it|do that|go ahead|change it|apply it|that['’]?s right)[\s,.!]*){1,4}\W*$", re.IGNORECASE)


def accepted(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """"응" after a change was held back: the change, as one ordinary correction."""
    if len(text) > 40 or not _YES.match(text):
        return None
    said = notes.last(a).get("Unread", "")
    if not said:
        return None
    try:
        asked = str(json.loads(said))
    except ValueError:
        return None
    from . import adopt
    got = adopt.take_up(a, text, n)
    if got is not None:
        return got
    _log.info("req.%d does what was held back: %s", n, asked[:80])
    a._now.all_read = True
    try:
        a.n = n - 1   # the message that is done now has the number of the one that accepts it
        return a._read(Message(asked, f"{whole(text)} ({asked})", getattr(text, "redacted", False)))
    finally:
        a._now.all_read = False


__all__ = ["accepted", "guard", "held", "hold", "left", "strangers", "words"]
