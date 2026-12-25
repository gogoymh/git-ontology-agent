"""More sums asked for in one sentence and answered at once: what a price earns, pay by the year, ages, interest, what a
next score has to be, equations, times elsewhere, and numbers written another way.

Like `calculator`, whose helpers it uses: every reader matches the whole sentence with every number it needs, nothing is
stored, and what was assumed is said."""
from __future__ import annotations

import datetime
import math
import unicodedata
from fractions import Fraction
from typing import Any, List, Optional

from . import algebra, arith, calculator, clock, derive, i18n
from .calculator import MAX_CHARS, VAT, _HEAD_EN, _TAIL_KO, _W, Answer, _amt, _full, _n, _re, _result, _won
from .everyday import _LASTING, _pick, _seconds
from .patterns import lazy

MAX_QUOTED = 2000
_A = calculator._A + r"(?!\d|[.,]\d)"   # a whole amount: "30%" is no 3 followed by 0%
_PC = r"\s?(?:%|퍼센트|프로|percent)"
_ASK = r"(?:은|는|이|가|을|를)?\s*(?:총|모두|결국|최종|전부)?\s*(?:얼마|몇|뭐|어떻게|구해|계산|알려)?[가-힣 %]{0,12}"
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = "(" + "|".join(f"{m[:3]}(?:{m[3:]})?" if len(m) > 3 else m for m in _MONTHS) + r")\.?"
_DATE = rf"(\d{{4}}\s?[-./년]\s?\d{{1,2}}\s?[-./월]\s?\d{{1,2}}일?|{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}|\d{{1,2}}(?:st|nd|rd|th)? {_MONTH},? \d{{4}}|오늘|today)".replace("(jan", "(?:jan")


def _day(text: str) -> datetime.date:
    if text in ("오늘", "today"):
        return datetime.date.today()
    nums = [int(x) for x in _re(r"\d+").findall(text)]
    word = _re(r"[a-z]{3,}").search(text)
    if word and len(nums) == 2:
        return datetime.date(nums[1], [m[:3] for m in _MONTHS].index(word.group()[:3]) + 1, nums[0])
    return datetime.date(*nums[:3])


def _fraction(x: Fraction) -> str:
    return _n(x) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


# --- prices -------------------------------------------------------------------------------------------------------------------
def _items_vat(t: str) -> Optional[Answer]:
    """"부가세 별도 5만원짜리 3개면 얼마야?"."""
    vat, count = r"(?:부가세|부가가치세|vat)", r"(\d{1,9})\s?(?:개|대|명|장|권|병|박스|세트|건)"
    m = _pick((rf"{vat}\s?(?P<how>별도|포함)(?:인|로|으로)?\s*({_A}){_W}\s*(?:짜리|인 ?(?:물건|제품|상품))?\s*{count}(?:를|을)?\s*(?:사|구매하|주문하|하)?(?:이면|면)?{_TAIL_KO}",
               rf"({_A}){_W}\s*짜리\s*{count}(?:에|를|을)?\s*{vat}\s?(?P<how>별도|포함)(?:하면|해서|이면|면|로)?{_TAIL_KO}",
               rf"{_HEAD_EN}(?P<n>\d{{1,9}}) (?:items|units|pieces|of them) at [₩$]?(?P<p>{_A}){_W}(?: each| apiece)?,? (?P<how>plus|excluding|before|including|with) vat(?: (?:included|in total))?"), t)
    if not m:
        return None
    g = m.groupdict()
    price, n = (g["p"], g["n"]) if g.get("p") else [x for x in m.groups() if x != g["how"]][:2]
    net = _amt(price) * int(n)
    if g["how"] in ("포함", "including", "with") and not t.startswith(price):
        return _result(t, net, f"부가세가 이미 든 가격 {_n(_amt(price))} × {n}개입니다.", f"The price of {_n(_amt(price))} × {n} already has VAT in it.")
    vat_ = net * VAT / 100
    return _result(t, net + vat_, f"공급가액 {_n(net)}에 부가세 {VAT}% {_n(vat_)}을 더했습니다.", f"That is {_n(net)} plus {VAT}% VAT of {_n(vat_)}.")


def _margin(t: str) -> Optional[Answer]:
    ask = r"\s*(?:마진(?:율|률)?|이익률|수익률|이윤(?:율)?)(?:은|는|이|가)?\s*[가-힣 %]{0,14}"
    m = _pick((rf"(?:원가|매입가|사입가)(?:가|는|이)?\s*(?P<a>{_A}){_W}\s*(?:짜리(?:를|을)?|인데|이고|인 ?(?:걸|것을|물건을|제품을|상품을)|에|를|을|,)?\s*(?:판매가|정가|판매 ?가격)?(?:가|는|이|를)?\s*(?P<b>{_A}){_W}\s*(?:에 ?(?:팔면|판매하면|팔 ?때)|이면|면|일 ?때)?,?{ask}",
               rf"(?P<a>{_A}){_W}\s*(?:에|으로|로)\s*(?:사서|사와서|사입해서|매입해서|떼서|떼어)\s*(?P<b>{_A}){_W}\s*(?:에|으로|로)\s*(?:팔면|판매하면|팔 ?때),?{ask}",
               rf"{_HEAD_EN}(?:the |my )?(?:profit |gross )?margin (?:if|when) (?:i|we|you) buy (?:it |something )?(?:at|for) [₩$]?(?P<a>{_A}){_W} and sell (?:it )?(?:at|for) [₩$]?(?P<b>{_A}){_W}",
               rf"{_HEAD_EN}(?:the |my )?(?:profit |gross )?margin (?:on|with|for) (?:a )?cost (?:of )?[₩$]?(?P<a>{_A}){_W} and (?:a )?(?:selling )?price (?:of )?[₩$]?(?P<b>{_A}){_W}"), t)
    if not m:
        return None
    cost, price = _amt(m.group("a")), _amt(m.group("b"))
    left = price - cost
    rate = left / price * 100
    up = f" 원가 대비로는 {_n(left / cost * 100)}%입니다." if cost else ""
    up_en = f" Measured against the cost it is {_n(left / cost * 100)}%." if cost else ""
    if left < 0:
        return Answer(f"마진율은 {_n(rate)}%로, 하나를 팔 때마다 {_n(-left)}{_won(t)[0]} 손해입니다. 판매가로 나눈 값입니다.", f"The margin is {_n(rate)}%: each one sold loses {_n(-left)}{_won(t)[1]}.")
    return Answer(f"마진율은 {_n(rate)}%입니다. 하나에 {_n(left)}{_won(t)[0]}이 남고, 판매가로 나눈 값입니다.{up}",
                  f"The margin is {_n(rate)}%: {_n(left)}{_won(t)[1]} left of a price of {_n(price)}.{up_en}")


def _list_price(t: str) -> Optional[Answer]:
    m = _full(r"(?:정가|판매가|소비자가|원래 ?가격|원래 ?값)(?:가|는|이|은)?\s*(\d.*)", t)
    return calculator._percent(m.group(1)) if m else None


def _stacked(t: str) -> Optional[Answer]:
    up = r"(?:할인|세일)"
    m = _full(rf"(?:({_A}){_W}\s*(?:에서|에|짜리(?:를|에)?|을|를)?\s*)?(\d{{1,2}}(?:\.\d{{1,4}})?){_PC}\s*{up}(?:에(?:다가?)?|하고|된 ?(?:가격|금액)에서?|받고|한 ?(?:다음|뒤|후)|후에?|,|\s)*\s*(?:추가(?:로)?|또|다시|거기에|중복)\s*(\d{{1,2}}(?:\.\d{{1,4}})?){_PC}\s*(?:를|을)?\s*(?:더\s*)?(?:추가\s*)?{up}(?:을|를)?\s*(?:받)?(?:이면|하면|으면|면)?,?\s*(?:총|모두|합쳐서|결국|실제로|실제)?\s*(?:(?:할인율|할인률)(?:은|이)?)?{_ASK}", t) \
        or _full(rf"(?:{_HEAD_EN}|how much is )(?:(?:the )?(?:total|combined|overall) discount (?:of|for|with|is) )?(?:[₩$]?({_A}){_W} (?:with |at )?)?(\d{{1,2}}(?:\.\d{{1,4}})?){_PC} off,? (?:plus|and|then|with)(?: then)? (?:an? )?(?:extra|additional|another|further) (\d{{1,2}}(?:\.\d{{1,4}})?){_PC}(?: off)?(?: in total)?", t)
    if not m:
        return None
    price, a, b = m.group(1), Fraction(m.group(2)), Fraction(m.group(3))
    keep = (100 - a) * (100 - b) / 100
    note = Answer(f"두 번째 할인은 이미 깎인 값에 붙어서 {_n(a)} + {_n(b)} = {_n(a + b)}%가 되지 않습니다.", f"The second one is taken off the price already cut, so it is not {_n(a)} + {_n(b)} = {_n(a + b)}%.")
    if price:
        return _result(t, _amt(price) * keep / 100, f"모두 {_n(100 - keep)}% 할인입니다. {note.ko}", f"It is {_n(100 - keep)}% off in total. {note.en}")
    return Answer(f"모두 {_n(100 - keep)}% 할인입니다. {note.ko}", f"That is {_n(100 - keep)}% off in total. {note.en}")


def _exchange(t: str) -> Optional[Answer]:
    """A rate said before the amount, or in the middle: the parts are put in the order `calculator` reads."""
    cur = calculator._CUR
    rate = _re(rf"(?:환율(?:은|이|을|를)?|(?:exchange )?rate(?: is| of)?)\s*(?:1\s?{cur}(?:에|당|=)\s*)?({_A})\s?(?:원|won|krw)?(?:일 ?때|이면|으로|이고|로|에)?").search(t)
    if not rate:
        return None
    left = t[:rate.start()] + " " + t[rate.end():]
    money = _re(rf"({_A})\s?{cur}(?:은|는|이|가|을|를)?(?![가-힣])").search(left)
    if not money:
        return None
    rest = left[:money.start()] + " " + left[money.end():]
    to = _re(rf"(?<![가-힣a-z]){cur}(?:로|으로)").search(rest)
    rest = _re(rf"(?<![가-힣a-z]){cur}(?:로|으로)").sub(" ", rest, count=1)
    if not _re(r"(?:환율|환전|한국 ?돈|원화|계산|환산|바꾸면|바꿔|하면|얼마|몇|해|줘|주세요|으로|로|야|예요|이야|좀|convert|how much|what|is|in|at|an?|the|,|\?|\s)*").fullmatch(rest):
        return None
    target = to.group(1) if to else "원" if money.group(2) not in ("원", "won", "krw") else ""
    return calculator._exchange(f"{money.group(1)}{money.group(2)}는 몇 {target}이야 환율 {rate.group(2)}원") if target else None


# --- pay and interest ------------------------------------------------------------------------------------------------------------
def _yearly(t: str) -> Optional[Answer]:
    m = _pick((rf"(?:월급|월|한 ?달에?|매달|매월)(?:이|은|에)?\s*({_A}){_W}\s*(?:씩)?\s*(?:을|를)?\s*(?:벌|받|이|내|모으|저축하)?(?:으면|면)?,?\s*(?:연봉|연 ?수입|연간|1년에?|1년이면|일 ?년에?|일 ?년이면)(?:으로|은|이|엔|에는)?{_TAIL_KO}",
               rf"{_HEAD_EN}(?:the )?(?:annual|yearly) (?:salary|pay|income) (?:at|for|of|if i (?:earn|make)) [₩$]?({_A}){_W} (?:a|per|each) month", rf"(?:if i (?:earn|make) )?[₩$]?({_A}){_W} (?:a|per|each) month,? (?:is )?(?:how much|what)(?: is (?:it|that|my salary))? (?:a|per) year"), t)
    if m:
        return _result(t, _amt(m.group(1)) * 12, "12개월치이고 세금과 상여금은 넣지 않았습니다.", "That is 12 months, without taxes or bonuses.")
    m = _pick((rf"연봉(?:이|은)?\s*({_A}){_W}\s*(?:이면|면|을|를)?\s*(?:12(?:개월|달)?(?:로|으로) 나누면\s*)?(?:월급|월|한 ?달에?|매달)(?:은|이|로|에)?{_TAIL_KO}",
               rf"{_HEAD_EN}(?:the )?monthly (?:salary|pay|income) (?:at|for|of|if i (?:earn|make)) [₩$]?({_A}){_W} (?:a|per|each) year"), t)
    return _result(t, Fraction(round(_amt(m.group(1)) / 12)), "세금을 떼기 전, 12개월로 나눈 금액입니다.", "That is one twelfth, before taxes.") if m else None


def _raise(t: str) -> Optional[Answer]:
    what = r"(?:연봉|월급|시급|가격|단가|매출|월세|요금|물가|집값|주가|값)"
    m = _full(rf"(?:{what}(?:이|가|은|는)?\s*)?({_A}){_W}\s*에서\s*({_A}){_W}\s*(?:이|가|으로|로)?\s*(?:되|오르|올리|올라가|인상되|인상하|늘|내리|떨어지|줄|바뀌)?(?:으면|면|었으면|었다면|ㄴ다면)?,?\s*(?:인상률|상승률|증가율|인하율|하락률|감소율|변화율|변동률|성장률)(?:은|는|이|가)?\s*[가-힣 %]{{0,14}}", t) \
        or _full(rf"{_HEAD_EN}(?:the )?(?:percent(?:age)? )?(?:raise|pay rise|growth rate|increase)(?: rate)? (?:from|if (?:my |the )?(?:salary|pay|price) goes from) [₩$]?({_A}){_W} to [₩$]?({_A}){_W}(?: in percent| as a percent(?:age)?)?", t)
    return calculator._percent(f"{m.group(1)}에서 {m.group(2)}이 되면 몇%") if m else None


def _doubling(t: str) -> Optional[Answer]:
    rate = rf"(?:연|매년|매달|월|연이율|연리)\s*(?:이율|이자(?:율)?|수익률)?\s*(?P<r>\d{{1,3}}(?:\.\d{{1,4}})?){_PC}(?:의)?\s*(?:복리)?(?:로|씩|이면|으로)?(?:\s*(?:불리면|굴리면|투자하면|늘면|오르면|성장하면))?"
    goal = rf"(?:(?:돈|원금|자산|투자금|예금|저축)(?:이|가|을|를)?\s*)?(?:(?P<a>{_A}){_W}\s*(?:이|가|을|를)?\s*)?(?P<b>{_A}{_W}|두 ?배|2배|세 ?배|3배)\s*(?:이|가|로|으로)?\s*(?:되|만들|불리|모으|늘|넘)(?:려면|으려면|는 ?데|기까지|리려면|면)"
    m = _pick((rf"{rate}\s*{goal}\s*(?:몇 ?(?:년|달|개월)|얼마나|언제)[가-힣 ]{{0,14}}", rf"(?P<a>{_A}){_W}\s*(?:이|가|을|를)\s*{rate}\s*(?P<b>{_A}{_W}|두 ?배|2배|세 ?배|3배)\s*(?:이|가|로|으로)?\s*(?:되|만들|불리|모으|늘|넘)(?:려면|으려면|는 ?데|기까지|리려면|면)\s*(?:몇 ?(?:년|달|개월)|얼마나|언제)[가-힣 ]{{0,14}}",
               rf"(?:how long|how many years) (?:does it take|will it take|would it take|until|for)(?: (?:my )?money| it)? ?to (?:grow from [₩$]?(?P<a>{_A}){_W} to [₩$]?(?P<b>{_A}|(?!))|(?P<twice>double|triple))(?: (?:my |the )?(?:money|investment))? (?:at|with) (?P<r>\d{{1,3}}(?:\.\d{{1,4}})?){_PC}(?: (?:compound(?:ed)?|interest|annually|a year|per year|yearly|compound interest|annual))*"), t)
    if not m:
        return None
    g = m.groupdict()
    r = Fraction(g["r"])
    if g.get("a"):
        first, last = _amt(g["a"]), None
        goal_ = g["b"]
    else:
        first, last, goal_ = Fraction(1), None, g.get("twice") or g["b"]
    fold = _re(r"두|2배|double").match(goal_) and 2 or _re(r"세|3배|triple").match(goal_) and 3 or 0
    if not g.get("a") and not fold:
        return None
    last = first * fold if fold else _amt(_re(_A).match(goal_).group())  # type: ignore[union-attr]
    if r <= 0 or not 0 < first < last:
        return Answer("그 이율로는 목표 금액에 닿지 않습니다.", "It never gets there at that rate.")
    n = math.log(last / first) / math.log(1 + r / 100)
    monthly = bool(_re(r"매달|(?<!개)월\s*(?:이율|이자율|이자)?\s*\d").search(t))
    unit = ("개월", "months") if monthly else ("년", "years")
    if n > 10000:
        return Answer("만 번 넘게 이자가 붙어야 해서 계산하지 않았습니다.", "It would take more than ten thousand periods, so I did not work it out.")
    whole = math.ceil(n - 1e-9)
    return Answer(f"약 {_n(Fraction(round(n, 1)).limit_denominator(10))}{unit[0]} 걸립니다. {'한 달' if monthly else '한 해'}에 한 번 {_n(r)}%가 붙으면 {whole}{'개월' if monthly else '년'}째에 목표를 채웁니다. 세금은 넣지 않았습니다.",
                  f"It takes about {_n(Fraction(round(n, 1)).limit_denominator(10))} {unit[1]}. With {_n(r)}% added once a {'month' if monthly else 'year'}, the goal is reached after {whole}. Taxes are not included.")


def _simple(t: str) -> Optional[Answer]:
    rate = rf"(?:연|연이율|연리)\s*(?:이율|이자(?:율)?|금리)?\s*(?P<r>\d{{1,3}}(?:\.\d{{1,4}})?){_PC}(?:의)?\s*단리(?:로|이자로|예금에|적금에)?"
    m = _pick((rf"(?:원금\s*)?(?P<a>{_A}){_W}(?:을|를|이|가)?\s*{rate}\s*(?P<n>\d{{1,3}})\s?(?P<u>년|개월|달)\s*(?:동안|간)?\s*(?:을|를)?\s*(?:맡기|예금하|넣어 ?두|투자하|굴리|두|빌리|지나|이)?(?:면|으면)?{_TAIL_KO}",
               rf"{rate}\s*(?:원금\s*)?(?P<a>{_A}){_W}(?:을|를|이|가)?\s*(?P<n>\d{{1,3}})\s?(?P<u>년|개월|달)\s*(?:동안|간)?\s*(?:을|를)?\s*(?:맡기|예금하|넣어 ?두|투자하|굴리|두|빌리|지나|이)?(?:면|으면)?{_TAIL_KO}",
               rf"{_HEAD_EN}[₩$]?(?P<a>{_A}){_W} at (?P<r>\d{{1,3}}(?:\.\d{{1,4}})?){_PC} simple interest (?:for|over|after) (?P<n>\d{{1,3}}) (?P<u>year|month)s?"), t)
    if not m:
        return None
    first, r, n = _amt(m.group("a")), Fraction(m.group("r")), Fraction(int(m.group("n")))
    gain = first * r / 100 * (n if m.group("u") in ("년", "year") else n / 12)
    return _result(t, first + gain, f"원금 {_n(first)}에 이자 {_n(gain)}을 더했고, 세금은 떼지 않았습니다.", f"That is {_n(first)} plus {_n(gain)} of interest, before taxes.")


def _by_period(t: str) -> Optional[Answer]:
    m = _full(rf"({_A}){_W}\s*(?:을|를)?\s*(\d{{1,5}})\s?(개월|달|년|주|일|회|번)\s*(?:으로|로|에 ?걸쳐|동안|간)?\s*(?:할부(?:로)?)?\s*(?:똑같이|고르게|균등하게)?\s*(?:나누면|나눠 ?내면|나눠서 ?내면|나누어 ?내면|내면|갚으면|하면),?\s*(?:월|한 ?달에?|매달|다달이|한 ?번에|하루에?|1년에|일주일에|한 ?주에)(?:은|는)?{_TAIL_KO}", t) \
        or _full(rf"{_HEAD_EN}[₩$]?({_A}){_W} (?:over|split over|divided over|spread over|paid over) (\d{{1,5}}) (month|year|week|day)s?(?:,? (?:per|a|each) (?:month|year|week|day))?", t)
    if not m:
        return None
    total, n = _amt(m.group(1)), int(m.group(2))
    each = total / n
    even = each.denominator == 1
    each = each if even or not _won(t)[0].startswith("원") else Fraction(round(each))
    return _result(t, each, "이자는 넣지 않았습니다." if even else "원 단위로 반올림했고 이자는 넣지 않았습니다." if _won(t)[0] == "원" else "", "No interest is included.")


# --- days ------------------------------------------------------------------------------------------------------------------------
def _age(t: str) -> Optional[Answer]:
    m = _pick((rf"{_DATE}\s*(?:생(?:이면|인데|은|인 ?사람은)?|에 ?태어(?:났으면|났는데|난 ?(?:사람은?|아이는?)?|나면|났다면))?\s*(?:지금|올해|오늘)?\s*(?:만 ?나이(?:로|는)?|만으로)?\s*(?:만\s*)?(?:몇 ?(?:살|세)|나이가?)[가-힣 ]{{0,12}}",
               rf"how old (?:is|am|are|would|will)(?: be)? (?:someone|a person|a child|i|you|he|she|they)?(?: be)? ?(?:if |who was |who were |when )?(?:i was |born |was |were )*(?:on |in )?{_DATE}", rf"{_HEAD_EN}(?:the )?age of (?:someone|a person) born (?:on )?{_DATE}"), t)
    today = datetime.date.today()
    if m and m.group(1) not in ("오늘", "today"):
        born = _day(m.group(1))
        if born > today:
            return Answer("아직 오지 않은 날입니다. 생년월일을 확인해 주세요.", "That day is still to come. Please check the date of birth.")
        years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        return Answer(f"만 {years}세입니다. 기준일은 오늘({today})입니다.", f"They are {years}, as of today ({today}).")
    m = _pick((r"((?:19|20)\d{2})년\s*생(?:이면|은|인 ?사람은)?\s*(?:올해|지금)?\s*(?:만\s*)?(?:몇 ?(?:살|세)|나이가?)[가-힣 ]{0,12}", r"how old is (?:someone|a person) born in ((?:19|20)\d{2})"), t)
    if m and int(m.group(1)) < today.year:
        years = today.year - int(m.group(1))
        return Answer(f"올해 생일이 지났으면 만 {years}세, 아직이면 만 {years - 1}세입니다.", f"They are {years} if this year's birthday has passed, {years - 1} if not.")
    return None


def _leap(t: str) -> Optional[Answer]:
    now = datetime.date.today()
    if _pick((r"(?:다음\s*)?(?:2월 ?29일|윤년|윤일)(?:은|는|이|가)?\s*(?:다음(?:에|은|엔)?\s*)?(?:언제|몇 ?년)[가-힣 ]{0,14}", r"when(?:'s| is| will be| does)? (?:the )?(?:next )?(?:leap year|leap day|february 29(?:th)?|feb\.? 29(?:th)?)(?: (?:next|again|come|be|happen|coming))*"), t):
        year = next(y for y in range(now.year, now.year + 9) if _leaps(y) and datetime.date(y, 2, 29) >= now)
        d = datetime.date(year, 2, 29)
        return Answer(f"{year}년 2월 29일 {calculator._DAYS_KO[d.weekday()]}요일입니다. 오늘부터 {_n(Fraction((d - now).days))}일 남았습니다.", f"The next one is {d}, a {calculator._DAYS_EN[d.weekday()]}, {_n(Fraction((d - now).days))} days from today.")
    m = _pick((r"(\d{4})년(?:은|이|도)?\s*윤년[가-힣 ]{0,8}", r"is (\d{4}) a leap year"), t)
    if m:
        yes = _leaps(int(m.group(1)))
        return Answer(f"{m.group(1)}년은 윤년{'입니다. 2월이 29일까지 있습니다.' if yes else '이 아닙니다. 2월이 28일까지입니다.'}", f"{m.group(1)} is {'a leap year' if yes else 'no leap year'}: its February has {29 if yes else 28} days.")
    return None


def _leaps(y: int) -> bool:
    return y % 4 == 0 and y % 100 != 0 or y % 400 == 0


def _week(t: str) -> Optional[Answer]:
    m = _pick((rf"{_DATE}\s*(?:은|는|이|가)?\s*(?:그 ?해(?:의|에서)?|올해(?:의|에서)?|일 ?년 ?중|1년 ?중)?\s*(?:몇 ?번째 ?주|몇 ?주 ?차|몇 ?주째)[가-힣 ]{{0,8}}", rf"(?:what|which) (?:iso )?week(?: number)?(?: of the year)? (?:is|was|has) {_DATE}(?: in)?"), t)
    if not m:
        return None
    d = _day(m.group(1))
    year, week, _ = d.isocalendar()
    return Answer(f"{d}은 {year}년의 {week}번째 주입니다. 월요일에 시작하고 첫 목요일이 든 주를 1주로 세는 ISO 기준입니다.", f"{d} is in week {week} of {year}, by the ISO count: weeks start on Monday, and week 1 has the year's first Thursday.")


# --- scores -----------------------------------------------------------------------------------------------------------------------
def _needed(t: str) -> Optional[Answer]:
    num = r"\d{1,4}(?:\.\d{1,2})?"
    m = _full(rf"(?:지금까지|이전|시험|점수가?|성적이?|\s)*({num}\s?점?(?:\s*(?:,|이랑|하고|과|와)\s*{num}\s?점?){{0,30}})\s*(?:을|를)?\s*(?:인데|이고|받았는데|받았고|맞았는데|이면|일 ?때|나왔는데)?,?\s*(?:전체\s*)?평균\s*(?:이|을)?\s*({num})\s?점?\s*(?:이|을|를)?\s*(?:되|받으|넘기|맞추|만들|나오|하)(?:려면|게 ?하려면)\s*(?:다음|마지막|이번|남은)?\s*(?:시험|과목|점수)?(?:은|는|에서|에는|에)?\s*(?:최소\s*)?몇 ?점[가-힣 ]{{0,16}}", t) \
        or _full(rf"(?:i (?:got|have|scored)|my scores (?:are|were)|with(?: scores of)?) ({num}(?:(?:,? and |, ){num}){{0,30}})[.,;]? (?:so far[.,;]? )?(?:what|how much|which score) (?:score )?(?:do i need|should i get|must i get)(?: (?:on|in) (?:the |my )?(?:next|last|final) (?:test|exam|one))? (?:to average|for an average of|to get an average of) ({num})(?: (?:on|in) (?:the |my )?(?:next|last|final) (?:test|exam|one))?", t)
    if not m:
        return None
    had = [Fraction(x) for x in _re(num).findall(m.group(1))]
    aim = Fraction(m.group(2))
    need = aim * (len(had) + 1) - sum(had)
    if need <= 0:
        return Answer(f"다음 시험이 0점이어도 평균 {_n(aim)}점을 넘습니다.", f"Even a 0 on the next one keeps the average at {_n(aim)} or more.")
    over = need > 100 and max([*had, aim]) <= 100
    return Answer(f"{_n(need)}점이어야 합니다. {len(had) + 1}번 평균이 {_n(aim)}점이 됩니다." + (" 100점 만점이면 한 번으로는 닿을 수 없습니다." if over else ""),
                  f"You need {_n(need)}: the average of the {len(had) + 1} is then {_n(aim)}." + (" Out of 100, one test is not enough." if over else ""))


# --- numbers written another way ----------------------------------------------------------------------------------------------------
def _as_fraction(t: str) -> Optional[Answer]:
    expr = r"([\d\s.,+\-*/×÷()]{1,80}?(?:\s*(?:더하기|빼기|곱하기|나누기|plus|minus|times|divided by)\s*[\d\s.,+\-*/×÷()]{1,40}?){0,6})"
    t = _re(r"(\d{1,9})분의 ?(\d{1,9})").sub(r"\2/\1", t)
    m = _full(rf"{expr}\s*(?:을|를|은|는|이|가)?\s*(기약 ?분수|분수|소수|백분율|퍼센트)(?:로|으로)\s*(?:바꾸면|바꿔|나타내면|나타내|쓰면|써|표현하면|표현해|고치면|변환하면|변환해|하면|계산하면|계산해)?{_TAIL_KO}", t) \
        or _full(rf"(?:{_HEAD_EN}|convert |write |turn ){expr} (?:as|to|into|in) (?:a )?(fraction|decimal|percent(?:age)?)(?: form)?", t)
    if not m:
        return None
    try:
        value = arith.exact(arith.parse(m.group(1)))
    except arith.ParseError:
        return None
    if _re(r".*분수|fraction").match(m.group(2)):
        if value.denominator > 10 ** 9:
            return None
        whole, rest = divmod(abs(value.numerator), value.denominator)
        mixed = f"({'-' if value < 0 else ''}{whole}과 {rest}/{value.denominator})" if whole and rest else ""
        return Answer(f"{_fraction(value)}{mixed}입니다.", f"That is {_fraction(value)}{mixed.replace('과', ' and') if mixed else ''}.")
    if m.group(2) in ("소수", "decimal"):
        exact = Fraction(str(arith.tidy(value))) == value
        return Answer(f"{'' if exact else '약 '}{_n(value)}입니다.", f"That is {'' if exact else 'about '}{_n(value)}.")
    return Answer(f"{_n(value * 100)}%입니다.", f"That is {_n(value * 100)}%.")


_CLOCK = {"초": (1, "초", "seconds"), "분": (60, "분", "minutes"), "시간": (3600, "시간", "hours")}


def _span(t: str) -> Optional[Answer]:
    m = _full(rf"{_LASTING}(?:은|는|이|가|을|를)?\s*(?:몇|총 ?몇|모두 ?몇)\s?(초|분|시간)[가-힣 ]{{0,8}}", t)
    lasts, unit = m.groups() if m else ("", "")
    if not m:
        m = _full(rf"how many (second|minute|hour)s (?:are )?(?:there )?(?:in|is) {_LASTING}", t)
        unit, lasts = ({"second": "초", "minute": "분", "hour": "시간"}[m.group(1)], m.group(2)) if m else ("", "")
    total = _seconds(lasts) if lasts.strip() else None
    if total is None:
        return None
    size, ko, en = _CLOCK[unit]
    return Answer(f"{_n(total / size)}{ko}입니다.", f"That is {_n(total / size)} {en}.")


def _pace(t: str) -> Optional[Answer]:
    num = r"(\d{1,7}(?:\.\d{1,6})?)"
    km, m_, mi = r"\s?(?:km/h|kph|km|킬로미터|킬로)", r"\s?(?:m/s|m|미터)", r"\s?(?:mph|마일|miles? per hour)"
    asks = r"(?:은|는|이|가|을|를|로|으로)?\s*"
    end = r"(?:로|으로)?\s*[가-힣 ]{0,12}"
    for pattern, factor, ko, en in (
            (rf"시속\s*{num}{km}{asks}초속\s*(?:으로\s*)?(?:몇|얼마)?{m_}?{end}|{_HEAD_EN}(?:convert )?{num}\s?(?:km/h|kph|km per hour) (?:in|to) (?:m/s|meters per second)", Fraction(5, 18), "초속 {}m", "{} m/s"),
            (rf"초속\s*{num}{m_}{asks}시속\s*(?:으로\s*)?(?:몇|얼마)?{km}?{end}|{_HEAD_EN}(?:convert )?{num}\s?(?:m/s|meters per second) (?:in|to) (?:km/h|kph|km per hour)", Fraction(18, 5), "시속 {}km", "{} km/h"),
            (rf"시속\s*{num}{mi}{asks}(?:시속\s*)?(?:몇|얼마)?{km}{end}|{_HEAD_EN}(?:convert )?{num}\s?(?:mph|miles per hour) (?:in|to) (?:km/h|kph|km per hour)", Fraction(1609344, 1000000), "시속 {}km", "{} km/h"),
            (rf"시속\s*{num}{km}{asks}(?:시속\s*)?(?:몇|얼마)?{mi}{end}|{_HEAD_EN}(?:convert )?{num}\s?(?:km/h|kph|km per hour) (?:in|to) (?:mph|miles per hour)", Fraction(1000000, 1609344), "시속 {}마일", "{} mph")):
        m = _full(pattern, t)
        if m:
            value = _n(Fraction(next(g for g in m.groups() if g)) * factor)
            return Answer(ko.format(value) + "입니다.", "That is " + en.format(value) + ".")
    return None


_ROMAN = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))


def _to_roman(n: int) -> str:
    out = ""
    for size, sign in _ROMAN:
        out, n = out + sign * (n // size), n % size
    return out


def _roman(t: str) -> Optional[Answer]:
    m = _pick((r"(\d{1,9})(?:년)?(?:을|를|은|는)?\s*로마 ?(?:숫자|수)(?:로|으로)?\s*[가-힣 ]{0,14}", rf"(?:{_HEAD_EN}|convert |write )(\d{{1,9}}) (?:in|to|as|into) (?:a )?roman(?: numerals?)?"), t)
    if m:
        n = int(m.group(1))
        if not 1 <= n <= 3999:
            return Answer("로마 숫자는 1부터 3999까지만 적을 수 있습니다.", "Roman numerals only go from 1 to 3999.")
        return Answer(f"{_to_roman(n)}입니다.", f"That is {_to_roman(n)}.")
    m = _pick((r"(?:로마 ?숫자\s*)([mdclxvi]{1,15})(?:은|는|을|를|이|가)?\s*(?:아라비아 ?숫자(?:로)?|숫자로)?\s*(?:몇|얼마|뭐|바꾸면|무엇)[가-힣 ]{0,10}", r"([mdclxvi]{1,15})(?:은|는|을|를)?\s*아라비아 ?숫자(?:로|으로)\s*[가-힣 ]{0,12}",
               r"(?:what is|convert) (?:the )?roman numeral ([mdclxvi]{1,15})(?: (?:to|in|as) (?:a )?numbers?)?"), t)
    if not m:
        return None
    sizes = {s: n for n, s in _ROMAN if len(s) == 1}
    seen = [sizes[c] for c in m.group(1).upper()]
    n = sum(-x if any(y > x for y in seen[i + 1:i + 2]) else x for i, x in enumerate(seen))
    if not 1 <= n <= 3999 or _to_roman(n) != m.group(1).upper():
        return Answer("바르게 적은 로마 숫자가 아닙니다.", "That is no Roman numeral written the usual way.")
    return Answer(f"{n}입니다.", f"That is {n}.")


def _function(t: str) -> Optional[Answer]:
    end = r"\s*(?:의 ?값)?(?:은|는|이|가)?\s*(?:얼마|몇|뭐|계산|알려|구해)?[가-힣 ]{0,8}"
    num = r"\(?\s*(-?\d{1,15}(?:\.\d{1,10})?)\s*"
    m = _full(rf"(?:{_HEAD_EN})(사인|코사인|탄젠트|sin|cos|tan)(?:e|ine|gent)?(?: of)?\s*{num}(도|°|degrees?|deg|라디안|radians?|rad)?\s*\)?{end}", t)
    if m:
        name = {"사인": "sin", "코사인": "cos", "탄젠트": "tan"}.get(m.group(1), m.group(1))
        x, unit = Fraction(m.group(2)), m.group(3) or ""
        if _re(r"라디안|rad").match(unit):
            value = getattr(math, name)(float(x))
        else:
            if name == "tan" and x % 180 == 90:
                return Answer(f"tan {_n(x)}도는 정의되지 않습니다.", f"tan {_n(x)}° is not defined.")
            value = getattr(math, name)(math.radians(float(x % 360)))
        note = Answer("", "") if unit else Answer(" 각도는 도(°)로 보았습니다.", " I read the angle in degrees.")
        got = _n(Fraction(repr(round(value, 10) + 0.0)))
        return Answer(f"{got}입니다.{note.ko}", f"That is {got}.{note.en}")
    m = _full(rf"(?:{_HEAD_EN})(상용로그|자연로그|로그|log10|log2|log|ln)(?: of)?\s*{num}\)?{end}", t)
    if not m:
        return None
    x = Fraction(m.group(2))
    if x <= 0:
        return Answer("0 이하인 수의 로그는 없습니다.", "Zero and negative numbers have no logarithm.")
    base = {"log2": "log2", "ln": "log", "자연로그": "log"}.get(m.group(1), "log10")
    value = getattr(math, base)(float(x))
    note = Answer(" 밑은 10으로 보았습니다.", " I took the base as 10.") if m.group(1) in ("log", "로그") else Answer("", "")
    got = _n(Fraction(repr(round(value, 10) + 0.0)))
    return Answer(f"{got}입니다.{note.ko}", f"That is {got}.{note.en}")


def _in_words(t: str) -> Optional[Answer]:
    m = _pick((rf"({_A})\s?(원|달러|개|명)?(?:을|를|은|는)?\s*(?:금액\s*)?한글(?:로|으로)\s*(?:써|쓰|적|읽|바꾸|바꿔|표기|뭐|어떻게|알려)[가-힣 ]{{0,12}}", rf"(?:write|spell(?: out)?|say|{_HEAD_EN}) ?[₩$]?({_A})(?: (won|dollars))? (?:in|out in|as) words"), t)
    if not m:
        return None
    n = _amt(m.group(1))
    if n.denominator != 1 or n >= 10 ** 15:
        return None
    unit = m.group(2) or ""
    return Answer(f"{derive.korean(int(n))}{' ' + unit if unit else ''}입니다.", f"That is {derive.english(int(n))}{' ' + unit if unit.isascii() and unit else ''}.")


def _letters(text: str, lang: str) -> Optional[str]:
    """"'안녕하세요' 글자 수 세줘": the quoted text is counted as it was written, and read as nothing else."""
    if len(text) > MAX_QUOTED:
        return None
    quoted = r"\s*[\"'“‘「](?P<q>[^\n]{1,1900})[\"'”’」]"
    m = _full(quoted + r"\s*(?:은|는|이|가|의)?\s*(?:총\s*)?(?:글자 ?수|몇 ?(?:글자|자)|문자 ?수)[가-힣 ]{0,14}[?？.!]*\s*", text) \
        or _full(r"\s*(?:how many (?:characters|letters)(?: are)?(?: there)? in|count the (?:characters|letters) (?:in|of)|character count of)" + quoted + r"\s*[?.!]*\s*", text[:1].lower() + text[1:])
    if not m:
        return None
    said = unicodedata.normalize("NFC", m.group("q"))
    full, bare = len(said), len("".join(said.split()))
    words = len(said.split())
    ko = f"공백을 포함하면 {full:,}자, 빼면 {bare:,}자이고 단어는 {words:,}개입니다." if full != bare else f"{full:,}자입니다."
    en = f"{full:,} characters with spaces, {bare:,} without, in {words:,} words." if full != bare else f"{full:,} characters."
    return ko if i18n.template_lang(lang) == "ko" else en


_READERS: List[Any] = [_items_vat, _margin, _list_price, _stacked, _exchange, _yearly, _raise, _doubling, _simple, _by_period, _age, _leap, _week, _needed,
                       _as_fraction, _span, _pace, _roman, _function, _in_words, algebra.two_numbers, algebra.equation, clock.elsewhere]
# A word one of the readers needs: compiling them all takes a while, which "예산 50만원으로 해줘" need not wait for.
_MAY_BE = lazy(r"부가세|부가가치세|vat|마진|이익률|수익률|이윤|정가|판매가|소비자가|원래|할인|세일|환율|rate\b|연봉|연간|연 ?수입|1년|일 ?년|월급|율은|률은|율이|률이|인상률|상승률|배|려면|단리|복리|나누|나눠|내면|"
               r"생|태어|나이|윤|2월|몇 ?번째|주 ?차|주째|평균|분수|소수|백분율|퍼센트|초|분|시속|로마|아라비아|사인|탄젠트|로그|한글|합이|=|방정식|몇 ?시|시간|시각|"
               r"\b(?:margin|off|salary|pay|income|year|raise|increase|growth|double|triple|grow|interest|over|old|age|leap|feb\w*|week|average|fraction|decimal|percent\w*|seconds|minutes|hours|km/h|kph|mph|m/s|"
               r"roman|sin\w*|cos\w*|tan\w*|log|log10|log2|ln|words|numbers|time)\b")
_BARE = lazy(r"(?<![\d가-힣])(?<!\d )(?=(?:천|만|십만|백만|천만|억) ?원)")


def answer(text: str, lang: str) -> Optional[str]:
    """The answer to a question of one of these kinds, or None when `text` is something else."""
    got = _letters(text, lang)
    if got is not None:
        return got
    if len(text) > MAX_CHARS or not _MAY_BE.search(text.lower()):
        return None
    return calculator.answer(_BARE.sub("1", text), lang, _READERS)   # "만원" is 10,000 won


__all__ = ["answer"]
