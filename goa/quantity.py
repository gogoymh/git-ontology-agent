"""Amounts with a unit, read in one place: "1시간 30분", "1m 75cm", 5'9", "an hour and a half", "시속 72km", "11m x 6m".

`find` gives every amount of a text as one `Quantity`, however many numbers it is written with, with what it can measure and how
much of it that is. A word can count two things ("분" minutes and people, "pounds" weight and money): `Quantity.sizes` keeps both, and
what takes the amount tells which one is meant. Every size is a Fraction, so nothing is rounded before the value is written.

The table of units is this one alone: a spec input names the unit it is counted in (`"measure": "cm"`), the calculator converts by it
(goa.calculator), and goa.restated writes the amounts of a message in the unit of the input they are for."""
from __future__ import annotations

import re
from fractions import Fraction
from functools import lru_cache
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import numerals
from .patterns import lazy

MAX_CHARS = 4000
_CM2 = Fraction(121, 10000)       # an area is counted in 121sts of a square metre: a pyeong is 400 of them
# kind -> (name in an answer, how many of the smallest it is, its name in English, how else it is written). "_" stands for a space.
TABLE: Dict[str, Tuple[Tuple[str, Any, str, str], ...]] = {
    "time": (("초", 1, "seconds", "second sec secs s"), ("분", 60, "minutes", "minute min mins m"), ("시간", 3600, "hours", "hour hr hrs h"),
             ("일", 86400, "days", "day d 날 일간"), ("주", 604800, "weeks", "week wk wks 주일 주간"), ("2주", 1209600, "fortnights", "fortnight")),
    "span": (("개월", 1, "months", "month mo mos 달 개월간"), ("분기", 3, "quarters", ""), ("년", 12, "years", "year yr yrs 해 년간")),
    "length": (("mm", 1, "mm", "밀리미터 밀리 millimeters millimeter millimetres millimetre mms"), ("cm", 10, "cm", "센티미터 센티 센치미터 센치 센찌 ㎝ centimeters centimeter centimetres centimetre cms"),
               ("m", 1000, "meters", "미터 메타 메터 meters meter metres metre"), ("km", 10 ** 6, "km", "킬로미터 킬로 키로미터 키로 ㎞ kilometers kilometer kilometres kilometre kms"),
               ("인치", Fraction(127, 5), "inches", "inch in"), ("피트", Fraction(1524, 5), "feet", "ft foot 푸트 풋"), ("야드", Fraction(4572, 5), "yards", "yard yd yds"),
               ("마일", Fraction(1609344), "miles", "mile mi"), ("리", Fraction(4320000, 11), "ri", ""), ("펄롱", Fraction(201168), "furlongs", "furlong"), ("해리", 1852000, "nautical miles", "nautical_miles nautical_mile nmi")),
    "weight": (("mg", 1, "mg", "밀리그램 milligrams milligram"), ("g", 1000, "g", "그램 그람 grams gram gr gms"), ("kg", 10 ** 6, "kg", "킬로그램 킬로그람 키로그램 킬로 키로 ㎏ kilograms kilogram kilos kilo kgs"),
               ("톤", 10 ** 9, "tons", "ton t tonnes tonne metric_tons"), ("파운드", Fraction(45359237, 100), "pounds", "lb lbs pound"), ("온스", Fraction(45359237, 1600), "ounces", "oz ounce"),
               ("근", 600000, "geun", ""), ("스톤", Fraction(45359237 * 14, 100), "stone", "stones")),
    "volume": (("ml", 1, "ml", "밀리리터 ㎖ cc 씨씨 milliliters milliliter millilitres millilitre"), ("dl", 100, "dl", "데시리터 deciliters"), ("l", 1000, "liters", "리터 ℓ liter litres litre lt ltr"),
               ("㎥", 10 ** 6, "m³", "m3 m³ 세제곱미터 입방미터 루베 cubic_meters cubic_meter cubic_metres"), ("갤런", Fraction(473176473, 125000), "gallons", "gallon gal gals"),
               ("쿼트", Fraction(473176473, 500000), "quarts", "quart qt"), ("배럴", Fraction(473176473 * 42, 125000), "barrels", "barrel bbl")),
    "area": (("㎠", _CM2, "cm²", "cm2 cm² 제곱센티미터 제곱센티 square_centimeters sq_cm"), ("㎡", 121, "m²", "m2 m² 제곱미터 평방미터 평방 헤베 회베 square_meters square_meter square_metres square_metre sqm sq_m sq_meters sq._m"),
             ("평", 400, "pyeong", ""), ("아르", 12100, "ares", "are"), ("헥타르", 1210000, "hectares", "ha hectare ㏊"), ("㎢", 121 * 10 ** 6, "km²", "km2 km² 제곱킬로미터 square_kilometers sq_km"),
             ("제곱피트", Fraction(9290304, 10 ** 8) * 121, "square feet", "ft2 ft² 평방피트 square_foot sqft sq_ft sq._ft"), ("에이커", Fraction(40468564224, 10 ** 7) * 121, "acres", "acre")),
    "speed": (("km/h", 1000, "km/h", "kph kmh kmph km/hr km/시간 ㎞/h kilometers_per_hour kilometres_per_hour"), ("m/s", 3600, "m/s", "mps m/sec m/초 ㎧ meters_per_second metres_per_second"), ("m/min", 60, "m/min", "m/분"), ("km/min", 60000, "km/min", "km/분"), ("km/s", 3600000, "km/s", "km/초"),
              ("mph", Fraction(1609344, 1000), "mph", "mi/h"), ("노트", 1852, "knots", "knot kn kt kts"), ("ft/s", Fraction(3048 * 3600, 10000), "ft/s", "fps")),
    "energy": (("Wh", 1, "Wh", "와트시 watt_hours watt_hour"), ("kWh", 1000, "kWh", "킬로와트시 킬로와트아워 킬로와트 ㎾h ㎾ kw kilowatt_hours kilowatt_hour kilowatt-hours kilowatt-hour kilowatts"),
               ("MWh", 10 ** 6, "MWh", "메가와트시 메가와트 megawatt_hours megawatt_hour"), ("GWh", 10 ** 9, "GWh", "기가와트시"), ("MJ", Fraction(2500, 9), "MJ", "메가줄 megajoules")),
    "data": (("kb", 1, "kb", ""), ("mb", 1024, "mb", "메가"), ("gb", 1024 ** 2, "gb", "기가"), ("tb", 1024 ** 3, "tb", "테라")),
    "age": (("살", 1, "years old", "세 years year yrs"),),
    "pages": (("쪽", 1, "pages", "페이지 page"),),
    "people": (("명", 1, "people", "인 사람 분 명분 persons person guests guest employees employee"),),
    "points": (("점", 1, "points", "point"),),
    "count": (("개", 1, "units", "대 장 권 병 잔 벌 켤레 자루 건 회 번 편 마리 세트 박스 통 주 unit pcs pieces piece items item servers server shares share"),),
}
MEASURED = ("time", "span", "length", "weight", "volume", "area", "speed", "energy", "data", "age")   # what has more than one unit
MONEY = "money"
_MONEY_WORDS = "원 won krw 달러 불 유로 엔 위안 파운드 dollars dollar euros euro eur yen jpy yuan cny pounds pound usd gbp"

# word -> [(kind, size, name)]
UNITS: Dict[str, List[Tuple[str, Fraction, str]]] = {}
ENGLISH: Dict[str, str] = {}
for _kind, _rows in TABLE.items():
    for _name, _size, _en, _more in _rows:
        ENGLISH[_name] = _en
        for _w in dict.fromkeys(w.replace("_", " ").lower() for w in [_name, *([_en] if "_" not in _en else []), *_more.split()]):
            UNITS.setdefault(_w, []).append((_kind, Fraction(_size), _name))
UNITS["miles per hour"] = UNITS["mph"]
UNITS["m"].reverse()     # a metre first, then a minute
for _w in _MONEY_WORDS.split():
    UNITS.setdefault(_w, []).append((MONEY, Fraction(1), _w))
_LONE = {"d", "s", "in", "h", "m", "are", "인", "날", "해", "번", "t", "세"}   # read only in the place such a short word has: see `_alone`

# --- the numbers -----------------------------------------------------------------------------------------------------------------
_DIGITS = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,12})?|\d{1,16}(?:\.\d{1,12})?"
_SCALE = {"천": 10 ** 3, "만": 10 ** 4, "십만": 10 ** 5, "백만": 10 ** 6, "천만": 10 ** 7, "억": 10 ** 8}
_EN_ONE = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_EN_TEN = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_EN_BIG = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
_EN_WORD = "|".join([*_EN_ONE, *_EN_TEN, *_EN_BIG])
EN_NUMBER = rf"(?:an? (?=hundred|thousand|million|billion))?(?:{_EN_WORD})(?:(?:-|\s(?:and\s)?)(?:{_EN_WORD})){{0,8}}"
_NATIVE = f"(?:{'|'.join(numerals._TENS)})?(?:{'|'.join(numerals._ONES)})|(?:{'|'.join(numerals._TENS)})"
_SINO = r"[일이삼사오육칠팔구십백천만억]{1,12}(?:점\s?[영공일이삼사오육칠팔구]{1,4})?"
_HALF_EN = r"\s(?:and a half|and one half|1/2)"
_PART_EN = r"half an?|half|(?:a )?quarter of an?|three[ -]quarters of an?|an?"
_PARTS = {"half": Fraction(1, 2), "qua": Fraction(1, 4), "thr": Fraction(3, 4)}


def _edge(word: str) -> str:
    if re.search(r"[a-z0-9]$", word):
        return r"(?![a-z0-9²³])"
    if re.search(r"[가-힣]$", word):
        return r"(?=$|[^가-힣]|[이가은는을를으로의인일라만도에야예였네입정기짜씩와과랑하부까면마임지죠말아맞요대때간동쯤더덜늘줄추올내빼근다걸넘초미어전후뒤안반이상한달]{1})"
    return ""


def _units() -> str:
    return "|".join(re.escape(w) + _edge(w) for w in sorted(UNITS, key=lambda w: (-len(w), w)))


_UNIT_PREFIX = lazy(rf"\s?(?P<unit>{_units()})(?![가-힣]{{3}})")


def kind_of(suffix: str) -> str:
    """The common kind word used by a bare-number reader that has yet to identify an input."""
    match = _UNIT_PREFIX.match(suffix)
    kinds = kinds_of(match["unit"]) if match else ()
    return kinds[0] if kinds else ""


def kinds_of(unit: str) -> Tuple[str, ...]:
    """Kinds other than money, with calendar spans grouped under time for loose-number matching."""
    return tuple(dict.fromkeys("time" if k == "span" else k for k, _, _ in UNITS.get(unit.lower(), ()) if k != MONEY))


_NUMBER = rf"(?:(?<![\d.,/a-z])(?P<frac>(?:\d{{1,3}} )?\d{{1,4}}/\d{{1,4}})|(?<![\d.,/a-z])(?P<d>{_DIGITS})(?P<scale>\s?(?:천만|백만|십만|만|천|억))?(?P<half>{_HALF_EN})?|(?<![a-z])(?P<en>{EN_NUMBER})(?P<half2>{_HALF_EN})?|(?<![a-z])(?P<part>{_PART_EN})(?=[\s-])|(?<![가-힣\d])(?P<ko>{_NATIVE}|반|{_SINO}))"
_AMOUNT = lazy(rf"(?P<speed>(?:시속|초속|분속|시간당|초당|분당)\s?)?{_NUMBER}(?:\s{{0,2}}|-)(?P<unit>{_units()})(?P<per>\s?(?:/|per\s|an?\s)\s?(?:hours?|hr|h|minutes?|min|seconds?|sec|s)(?![a-z]))?(?P<more>\sand\s(?:a|one)\s(?:half|(?P<quarter>quarter))|\s?반(?=$|[^가-힣]|[으이을만짜동간에정쯤씩은는도더로과와인였]))?")
_FEET = lazy(r"(?<![\w.,'\"])(?P<ft>\d{1,2})\s?(?:['’′]|(?:ft|feet|foot|피트)\.?(?=\s?\d))\s?(?P<in>\d{1,2}(?:\.\d{1,2})?)(?:\s?(?:[\"”″]|''|inches|inch|in|인치)|(?=$|[\s,.!?]))(?![a-z\d])")
_INCHES = lazy(r"(?<![\w.,\"“])(?P<n>\d{1,3}(?:\.\d{1,3})?)\s?[\"″](?![\w])")
_SAID = {"이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "이레": 7, "여드레": 8, "아흐레": 9, "열흘": 10, "보름": 15}
_DAYS = lazy(rf"(?<![가-힣])(?:{'|'.join(_SAID)})(?![가-힣]{{3}})|(?<![가-힣])하루(?=만|로|짜리|\s?(?:더|늘|줄|추가|빼))")
_VAGUE = lazy(r"(?:(?<![가-힣])(?:몇|여러|서너|두세|두어|너덧|수십|몇십)\s?(?P<ko>" + "|".join(sorted((re.escape(w) + _edge(w) for w in UNITS if re.search("[가-힣]", w)), key=len, reverse=True))
              + r")|\b(?:several|a few|some|many|a couple of|a couple|a number of)\s(?P<en>" + "|".join(sorted((re.escape(w) + _edge(w) for w in UNITS if w.isascii() and len(w) > 1), key=len, reverse=True)) + r"))")
_BY_HAND = lazy(r"(?:(?<![가-힣])(?:한|두|세|네|다섯|여섯|열)|\d{1,4}|\b(?:an?|one|two|three|four|five|six|ten))\s?(?P<w>뼘|걸음|발짝|(?:hand\s?)?spans?\b|paces?\b|컵(?![가-힣])|cups?\b|양동이|buckets?\b|jerry ?cans?\b)")
_RATE_KO = lazy(r"(?:에(?!요|서)|당|마다|에는?)(?=$|\s|[,.])")
_GAP = lazy(r"\s?(?:하고도?\s|하고|이랑\s|and\s|,\s)?")
_LEFT = lazy(r"\s?(?P<n>\d{1,2})(?=$|[,.!?)]|\s(?!\d)(?![a-z가-힣%]{0,3}\d)(?=[가-힣(])|인데|이고|에(?!\s?\d)|이야|이에요|예요|으로|로|이면|면|은|는)")
_BELOW = {"m": ("length", 10), "피트": ("length", Fraction(127, 5)), "시간": ("time", 60)}   # "1m 75", "5 ft 9", "1시간 30"
_AN = lazy(r"(?:^|[,:;(=]|\b(?:by|for|over|within|is|was|be|were|to|another|of|about|only|extra|exactly|takes?|lasts?|last|term|length|duration|time|period|life|held|service|used|service:|for:))\s{0,3}$")


class Quantity(NamedTuple):
    start: int
    end: int
    said: str
    sizes: Dict[str, Fraction]      # kind -> how much of its smallest unit; empty when it names no one amount ("몇 년")
    unit: str                       # its unit as it is written, the largest one of several
    kinds: Tuple[str, ...]          # what it may measure, also when it names no amount
    single: bool = True             # one number and one unit: nothing had to be put together
    number: Any = None              # that number


def _english(words: str) -> Fraction:
    total = part = Fraction(0)
    for w in re.split(r"[\s-]+", words):
        if w in ("and", ""):
            continue
        if w in ("a", "an"):
            part = Fraction(1)
        elif w in _EN_BIG:
            part = (part or 1) * _EN_BIG[w]
            if w != "hundred":
                total, part = total + part, Fraction(0)
        else:
            part += _EN_ONE[w] if w in _EN_ONE else _EN_TEN[w]
    return total + part


def _korean(word: str) -> Optional[Fraction]:
    if word == "반":
        return Fraction(1, 2)
    tens = next((w for w in numerals._TENS if word.startswith(w)), "")
    rest = word[len(tens):]
    if tens and not rest or rest in numerals._ONES:
        return Fraction(numerals._TENS.get(tens, 0) + numerals._ONES.get(rest, 0))
    whole, _, tail = word.partition("점")
    n = numerals.sino(whole)
    if n is None:
        return None
    return Fraction(n) + (Fraction("0." + "".join(str("영일이삼사오육칠팔구".index(c.replace("공", "영"))) for c in tail.strip())) if tail else 0)


def number_of(m: "re.Match[str]") -> Optional[Fraction]:
    """The number a match of `_NUMBER` writes."""
    g = m.groupdict()
    if g["frac"]:
        words = g["frac"].split()
        top, bottom = map(int, words[-1].split("/"))
        return (int(words[0]) if len(words) > 1 else 0) + Fraction(top, bottom) if bottom else None
    if g["d"]:
        return Fraction(g["d"].replace(",", "")) * _SCALE.get((g["scale"] or "").strip(), 1) + (Fraction(1, 2) if g["half"] else 0)
    if g["en"]:
        return _english(g["en"]) + (Fraction(1, 2) if g["half2"] else 0)
    if g["part"]:
        w = re.sub(r"^a (?=q)", "", g["part"])
        return _PARTS.get(w[:4] if w.startswith("half") else w[:3], Fraction(1))
    return _korean(g["ko"])


# Spellings that only need a different numeric notation, independent of the input's unit.
_EN_SCALED = lazy(rf"(?<![a-z\d.,])(?P<n>{_DIGITS}|(?:a|one|two|three|four|five|six|seven|eight|nine) and a half) (?P<scale>thousand|million|billion)(?![a-z])")
_PERCENTAGE = lazy(rf"(?<![\d.,a-z가-힣])(?P<n>{_DIGITS}|(?:{EN_NUMBER})(?:{_HALF_EN})?|{_SINO})\s?(?P<u>per cent\b|percent\b|pct\b|퍼센트|프로(?![가-힣]{{2}})|[%％])")
_BARE_EN = lazy(rf"\b(?P<n>{EN_NUMBER})(?=\s*(?:[,.!?]|$))")
_BARE_LEAD = lazy(r"(?:[:=,]|\b(?:is|were|was|to|riders|shares|units|people|guests))\s{0,2}$")
_WON_WORDS = lazy(rf"\b(?P<n>(?:a )?(?:{EN_NUMBER}))\s(?P<unit>won|krw)\b")
_KO_WON = lazy(r"(?<![가-힣\d])(?P<n>[만억] [이삼사오육칠팔구십백천 ]{1,16})(?=원)")


def notation(text: str) -> str:
    """Write explicit money and percentages with digits while leaving the other words in place."""
    if len(text) > MAX_CHARS:
        return text
    def scaled(m: "re.Match[str]") -> str:
        n = m["n"].lower()
        value = Fraction(n.replace(",", "")) if n[0].isdigit() else _english(n.split(" and ")[0]) + Fraction(1, 2)
        return written(value * _EN_BIG[m["scale"].lower()])
    def percent(m: "re.Match[str]") -> str:
        n = m["n"].lower()
        if n[0].isdigit():
            value = Fraction(n.replace(",", ""))
        elif n.isascii():
            value = _english(n.split(" and a half")[0]) + (Fraction(1, 2) if n.endswith(" and a half") else 0)
        else:
            value = _korean(n)
        return written(value) + "%" if value is not None else m.group()
    text = _EN_SCALED.sub(scaled, text)
    text = _WON_WORDS.sub(lambda m: written(_english(m["n"].lower())) + " " + m["unit"], text)
    text = _KO_WON.sub(lambda m: str(numerals.sino(m["n"].replace(" ", "")) or m["n"]), text)
    text = _PERCENTAGE.sub(percent, text)
    return _BARE_EN.sub(lambda m: written(_english(m["n"].lower())) if _BARE_LEAD.search(text[max(0, m.start()-18):m.start()].lower()) else m.group(), text)


def tail(text: str) -> Optional[Quantity]:
    """A measured amount at the end of a clause, following an item name."""
    return next((q for q in reversed(find(text.lower())) if q.end == len(text) and q.start and text[q.start - 1] in " :=："), None)


def scalar(value: Fraction) -> Any:
    return int(value) if value.denominator == 1 else float(value)


def _alone(m: "re.Match[str]", t: str, unit: str) -> bool:
    """Whether a unit of one letter, or one that is a word of its own, is a unit there."""
    if unit == "in":
        return re.match(r"\s*(?:$|[,.;)])", t[m.end("unit"):]) is not None
    if unit in ("are", "날", "해"):
        return False
    if unit == "번":
        return False
    if unit == "인":
        return bool(m.group("d")) and re.match(r"\s*(?:$|[,.;)]|으로|로|이|가|은|는|기준)", t[m.end("unit"):]) is not None
    return bool(m.group("d") or m.group("frac"))


def _one(m: "re.Match[str]", t: str) -> Optional[Quantity]:
    unit, n = m.group("unit"), number_of(m)
    if n is None or unit in _LONE and not _alone(m, t, unit):
        return None
    if m.group("part") in ("a", "an") and not m.group("more") and unit != "fortnight" and not _AN.search(t[max(0, m.start() - 16):m.start()]):
        return None      # "40000 an hour", "3 posts a week": so much for each
    if m.group("part") == "half" and not re.match(r"half[\s-](?:year|hour|day|month|mile)", m.group()):
        return None
    if not m.group("d") and _RATE_KO.match(t, m.end("unit")) and not m.group("more"):
        return None      # "한 달에", "일주일에"
    if unit == "년" and m.group("d") and "," not in m.group("d") and 1900 <= n <= 2100 or m.group("ko") in ("일", "이") and unit in ("일", "시간", "인", "분"):
        return None
    if unit == "일" and re.match(r" ?(?:때|경우)", t[m.end("unit"):]):
        return None      # "30일 때": "when it is 30"
    if unit == "분" and re.match(r"\s?의\s?\d", t[m.end("unit"):]):
        return None      # "3분의 1"
    rows = UNITS[unit]
    whole = Fraction(1, 4) if m.group("quarter") else Fraction(1, 2) if m.group("more") else 0
    start = m.start()
    sign = re.search(r"(?:\bminus|\bnegative|마이너스)\s?$", t[max(0, start - 10):start])
    negative = bool(sign or start and t[start - 1] in "-−" and (start == 1 or t[start - 2] in " \t(:,="))
    number = -(n + whole) if negative else n + whole
    sizes = {kind: number * size for kind, size, _ in rows}
    end = m.end("unit") if not m.group("per") else m.end("per")
    per = (m.group("speed") or "").strip() or (m.group("per") or "").strip(" /").replace("per ", "").replace("an ", "").replace("a ", "").strip()
    if negative:
        start -= len(sign.group()) if sign else 1
    if m.group("speed") and "speed" in sizes:
        start = m.end("speed")
        return Quantity(start, end, t[start:end], sizes, unit, ("speed",), True, n)
    if m.group("speed") and "length" not in sizes:
        if MONEY in sizes and per in ("시간당", "분당", "초당"):
            start = m.end("speed")
            return Quantity(start, end, t[start:end], sizes, unit, (MONEY,), True, number)
        return Quantity(m.start(), end, t[m.start():end], {}, unit, ("speed",))
    if per and "length" in sizes:
        each = 1 if per[0] in "h시" else 60 if per[0] in "m분" else 3600
        sizes = {"speed": sizes["length"] * each / 1000}
    else:
        end = m.end() if m.group("more") and not m.group("per") else m.end("unit")
        start = m.end("speed") if m.group("speed") else start
    return Quantity(start, end, t[start:end], sizes, unit, tuple(sizes), not m.group("more"), number)


@lru_cache(maxsize=16)
def _found(t: str) -> Tuple[Quantity, ...]:
    return tuple(_find(t))


def find(t: str) -> List[Quantity]:
    """What `_find` finds; the readers of one message ask for the same text many times."""
    return list(_found(t[:MAX_CHARS]))


def _find(t: str) -> List[Quantity]:
    """Every amount with a unit in `t` (lowercased), in order, none overlapping another. A long text is read up to MAX_CHARS."""
    if not _MAY.search(t):
        return []
    out: List[Quantity] = []
    for m in _FEET.finditer(t):
        size = int(m.group("ft")) * Fraction(1524, 5) + Fraction(m.group("in")) * Fraction(127, 5)
        out.append(Quantity(m.start(), m.end(), m.group(), {"length": size}, "ft", ("length",), False))
    for m in _INCHES.finditer(t):
        if not _hit(out, m):
            out.append(Quantity(m.start(), m.end(), m.group(), {"length": Fraction(m.group("n")) * Fraction(127, 5)}, "inch", ("length",), True, Fraction(m.group("n"))))
    for m in _DAYS.finditer(t):
        n = _SAID.get(m.group(), 1)
        out.append(Quantity(m.start(), m.end(), m.group(), {"time": Fraction(86400 * n)}, "일", ("time",), True, Fraction(n)))
    for m in _VAGUE.finditer(t):
        word = m.group("ko") or m.group("en")
        out.append(Quantity(m.start(), m.end(), m.group(), {}, word, tuple(k for k, _, _ in UNITS[word])))
    for m in _BY_HAND.finditer(t):
        if not _hit(out, m):
            out.append(Quantity(m.start(), m.end(), m.group(), {}, m.group("w"), ("volume",) if re.match("컵|cup|양|buck|jer", m.group("w")) else ("length",)))
    at = 0
    while True:
        m = _AMOUNT.search(t, at)
        if m is None:
            break
        q = None if _hit(out, m) else _one(m, t)
        at = max(q.end if q is not None else m.start() + 1, m.start() + 1)
        if q is None and m.group("d"):
            at = max(at, m.end("d"))
        if q is not None:
            out.append(q)
    out.sort(key=lambda q: q.start)
    return _joined(out, t)


_MAY = lazy(r"\d|[일이삼사오육칠팔구십백천만한두세네열반몇스서마예여아섯곱덟홉물른흔쉰순든틀흘새레루름러너]|\b(?:an?|half|several|some|few|many|three|(?:" + _EN_WORD + r"))\b|(?:" + "|".join(_EN_TEN) + ")")


def _hit(out: List[Quantity], m: "re.Match[str]") -> bool:
    return any(q.start < m.end() and m.start() < q.end for q in out[-40:]) if out else False


def _smallest(q: Quantity, kind: str) -> Fraction:
    return next((size for k, size, _ in UNITS.get(q.unit, ()) if k == kind), Fraction(0))


def _joined(found: List[Quantity], t: str) -> List[Quantity]:
    """"1시간" and "30분" beside each other as one amount, and the bare number after "1m" in "1m 75"."""
    out: List[Quantity] = []
    last = Fraction(0)     # the size of the smallest unit in the amount so far
    for q in found:
        prev = out[-1] if out else None
        if prev is not None and q.start - prev.end <= 6 and _GAP.fullmatch(t[prev.end:q.start]):
            for kind in ("time", "span", "length", "weight"):
                if kind in prev.kinds and kind in q.kinds and kind in (prev.sizes or prev.kinds) and (prev.sizes or not q.sizes):
                    size = _smallest(q, kind)
                    comma = "," in t[prev.end:q.start]
                    if size >= last or comma and kind not in ("time", "span"):
                        continue
                    if prev.sizes and q.sizes and q.sizes[kind] >= last:
                        continue
                    sizes = {kind: prev.sizes[kind] + q.sizes[kind]} if prev.sizes and q.sizes else {}
                    out[-1] = Quantity(prev.start, q.end, t[prev.start:q.end], sizes, prev.unit, (kind,), False)
                    last = size
                    break
            else:
                out.append(q)
                last = _least(q)
            continue
        out.append(q)
        last = _least(q)
    for i, q in enumerate(out):
        name = next((n for _, _, n in UNITS.get(q.unit, ()) if n in _BELOW), "")
        if name and q.single and q.sizes and q.number is not None and q.number.denominator == 1:
            m = _LEFT.match(t, q.end)
            if m and (i + 1 == len(out) or out[i + 1].start >= m.end()):
                kind, size = _BELOW[name]
                if kind in q.sizes and int(m.group("n")) * size < _smallest(q, kind):
                    out[i] = Quantity(q.start, m.end("n"), t[q.start:m.end("n")], {kind: q.sizes[kind] + int(m.group("n")) * size}, q.unit, (kind,), False)
    return out


def _least(q: Quantity) -> Fraction:
    return next((_smallest(q, k) for k in q.kinds if k in ("time", "span", "length", "weight")), Fraction(0))


# --- the unit something is counted in ----------------------------------------------------------------------------------------------------
class Measure(NamedTuple):
    kind: str
    size: Fraction
    name: str          # as in TABLE


@lru_cache(maxsize=256)
def measure(word: str) -> Optional[Measure]:
    """The unit called `word` ("cm", "hour", "㎡"), or None."""
    rows = UNITS.get(word.lower().strip())
    rows = [r for r in rows or () if r[0] in MEASURED]
    if word.strip().lower() == "m":
        rows = [r for r in rows if r[0] == "length"]
    return Measure(*rows[0]) if rows else None


def _per_hour(q: Quantity) -> bool:
    return any(name in ("km", "마일") for _, _, name in UNITS.get(q.unit, ()))


def into(q: Quantity, to: Measure) -> Optional[Fraction]:
    """How many of the unit `to` the amount is; None when it is something else, or cannot be told ("2일" in hours of work)."""
    if to.kind == "speed" and "length" in q.sizes and "speed" not in q.sizes and _per_hour(q):
        return q.sizes["length"] / 1000 / to.size        # "속도 72km": an hour is meant
    size = q.sizes.get(to.kind)
    if size is None:
        return None
    return size / to.size


def known(words: str) -> bool:
    """Whether `words` are an amount of something that has a unit, or a number of people."""
    return any(set(q.kinds) & {*MEASURED, "people"} for q in find(words.lower()))


def fits(q: Quantity, to: Measure) -> bool:
    """Whether the amount is of the kind the unit measures, whatever number it is."""
    return to.kind in q.kinds or to.kind == "speed" and _per_hour(q)


_KO = {"m": "미터", "l": "리터", "km/h": "km"}


def written(value: Fraction) -> str:
    """The value as a message writes it: exact where it ends, to twelve digits where it does not."""
    if value.denominator == 1:
        return str(value.numerator)
    for digits in range(1, 8):
        if (value * 10 ** digits).denominator == 1:
            return f"{float(value):.{digits}f}"
    return f"{float(value):.12f}".rstrip("0").rstrip(".")


def say(value: Any, to: Measure, ko: bool, shown: bool = False) -> str:
    """"1.5시간", "175 cm", "시속 72km": `value` in the unit `to`. `shown`: rounded, as an answer shows it."""
    from . import i18n
    n = i18n.number(float(value) if Fraction(value).denominator != 1 else int(value)) if shown else written(Fraction(value))
    if ko:
        return ("시속 " if to.name == "km/h" else "") + n + _KO.get(to.name, to.name)
    word = ENGLISH[to.name]
    return f"{n} {word[:-1] if n == '1' and word.endswith('s') and len(word) > 3 else word}"


__all__ = ["MEASURED", "TABLE", "UNITS", "ENGLISH", "Measure", "Quantity", "find", "fits", "into", "known", "measure", "say", "written"]
