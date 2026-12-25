"""What time it is somewhere else: "2026년 12월 26일 오후 3시는 뉴욕 시간으로 몇 시야?".

The time zones are those of the computer, read by `zoneinfo`, summer time and all. A computer without them (Windows
has none of its own) gets told so: a time worked out from a fixed offset would be wrong for half of the year."""
from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import days, log
from .calculator import Answer, NeedsFact, _re

_log = log.get("clock")

# zone -> its name in Korean and English, and what else it is called
_ROWS: Tuple[Tuple[str, str, str, str], ...] = (
    ("Asia/Seoul", "한국", "Seoul", "서울|부산|korea|korean|kst"),
    ("Asia/Tokyo", "도쿄", "Tokyo", "일본|동경|오사카|japan|osaka|jst"),
    ("Asia/Shanghai", "베이징", "Beijing", "중국|북경|상하이|상해|china|shanghai"),
    ("Asia/Hong_Kong", "홍콩", "Hong Kong", ""),
    ("Asia/Taipei", "타이베이", "Taipei", "대만|타이완|taiwan"),
    ("Asia/Singapore", "싱가포르", "Singapore", "싱가폴"),
    ("Asia/Bangkok", "방콕", "Bangkok", "태국|thailand"),
    ("Asia/Ho_Chi_Minh", "베트남", "Vietnam", "호치민|하노이|hanoi|ho chi minh city"),
    ("Asia/Manila", "마닐라", "Manila", "필리핀|philippines"),
    ("Asia/Jakarta", "자카르타", "Jakarta", ""),
    ("Asia/Kolkata", "인도", "India", "뉴델리|델리|뭄바이|new delhi|delhi|mumbai|bangalore"),
    ("Asia/Dubai", "두바이", "Dubai", ""),
    ("Europe/Istanbul", "이스탄불", "Istanbul", "튀르키예|터키|turkey"),
    ("Europe/Moscow", "모스크바", "Moscow", ""),
    ("Europe/London", "런던", "London", "영국|uk|england"),
    ("Europe/Paris", "파리", "Paris", "프랑스|france"),
    ("Europe/Berlin", "베를린", "Berlin", "독일|프랑크푸르트|뮌헨|germany|frankfurt|munich"),
    ("Europe/Madrid", "마드리드", "Madrid", "스페인|바르셀로나|spain|barcelona"),
    ("Europe/Rome", "로마", "Rome", "이탈리아|밀라노|italy|milan"),
    ("Europe/Amsterdam", "암스테르담", "Amsterdam", "네덜란드"),
    ("Europe/Zurich", "취리히", "Zurich", "스위스|switzerland"),
    ("America/New_York", "뉴욕", "New York", "워싱턴|보스턴|미국 동부|nyc|boston|washington dc"),
    ("America/Chicago", "시카고", "Chicago", "미국 중부|텍사스|댈러스|dallas|houston"),
    ("America/Denver", "덴버", "Denver", "미국 산지"),
    ("America/Los_Angeles", "로스앤젤레스", "Los Angeles", "엘에이|la|샌프란시스코|시애틀|실리콘밸리|미국 서부|san francisco|seattle|silicon valley"),
    ("Pacific/Honolulu", "하와이", "Hawaii", "호놀룰루|honolulu"),
    ("America/Toronto", "토론토", "Toronto", ""),
    ("America/Vancouver", "밴쿠버", "Vancouver", ""),
    ("America/Sao_Paulo", "상파울루", "São Paulo", "sao paulo"),
    ("Australia/Sydney", "시드니", "Sydney", "멜버른|melbourne"),
    ("Pacific/Auckland", "오클랜드", "Auckland", "뉴질랜드|new zealand"),
    ("UTC", "협정 세계시", "UTC", "gmt|그리니치"),
)
_PLACES: Dict[str, Tuple[str, str, str]] = {}
for _zone, _ko, _en, _more in _ROWS:
    for _word in (_ko, _en.lower(), *filter(None, _more.split("|"))):
        _PLACES[_word] = (_zone, _ko, _en)
_WIDE = {"미국": "뉴욕이나 로스앤젤레스", "캐나다": "토론토나 밴쿠버", "호주": "시드니", "브라질": "상파울루", "러시아": "모스크바",
         "usa": "New York or Los Angeles", "the us": "New York or Los Angeles", "america": "New York or Los Angeles", "canada": "Toronto or Vancouver", "australia": "Sydney", "brazil": "São Paulo", "russia": "Moscow"}
_WORDS = "|".join(sorted([*_PLACES, *_WIDE], key=len, reverse=True))
_PLACE = rf"(?<![a-z가-힣])({_WORDS})(?![a-z])(?:(?:에서|으로|에|의|은|는|이|가|로)(?![가-힣]))?"
_CLOCK = (r"(?:(오전|오후|새벽|아침|낮|저녁|밤|am|pm)\s*)?(?<![\d.:])(\d{1,2})(?:\s?시(?!간)(?:\s?(?:(\d{1,2})\s?분|(반)))?|:(\d{2})(?!\d)|(?=\s?(?:am|pm|a\.m\.|p\.m\.|o'clock)))"
          r"\s?(am\b|pm\b|a\.m\.?|p\.m\.?|o'clock)?|(정오|자정|noon|midnight)")
_DATE = r"(?<!\d)(\d{4})\s?[-./년]\s?(\d{1,2})\s?[-./월]\s?(\d{1,2})일?"
_NEAR = {"오늘": 0, "내일": 1, "모레": 2, "어제": -1, "today": 0, "tomorrow": 1, "yesterday": -1}
_FILL_KO = _re(r"(?:현지|시간|시각|기준|지금|현재|몇 ?시|이면|일 ?때|이라면|인데|으로|에서|에는|에|은|는|이|가|면|로|의|야|이야|이지|지|인가요|예요|이에요|인지|알려|줘|주세요|바꾸면|변환하면|환산하면|바꿔|변환해|환산해|거기|이고|,|\s)*")
_FILL_EN = _re(r"(?:what|which|time|is|it|will|would|be|in|at|when|if|on|to|the|local|now|right|currently|current|convert|please|tell|me|['’]s|s\b|and|here|,|\s)*")


def _clock(m: Any) -> Optional[Tuple[int, int]]:
    word, hour, minute, half, colon, after, whole = m.groups()
    if whole:
        return (12, 0) if whole in ("정오", "noon") else (0, 0)
    h, mi = int(hour), int(minute or colon or (30 if half else 0))
    half_day = (after or word or "").replace(".", "")
    if half_day and h > 12 or h > 24 or mi > 59:
        return None
    if half_day in ("오후", "저녁", "pm") or half_day == "밤" and 5 <= h < 12 or half_day == "낮" and h < 6:
        h = h % 12 + 12
    elif half_day in ("오전", "새벽", "아침", "am", "밤") and h == 12:
        h = 0
    return h % 24, mi


def _zone_of(name: str) -> datetime.tzinfo:
    if name == "UTC":
        return datetime.timezone.utc
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError   # few messages ask for a time elsewhere
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, OSError) as e:
        _log.warning("no time zone data for %s: %s", name, e)
        raise NeedsFact("이 컴퓨터에 시간대 자료가 없어 현지 시각을 계산하지 않았습니다. ‘pip install tzdata’로 자료를 설치하면 계산할 수 있습니다.",
                        "This computer has no time zone data, so I worked out no time. Installing it with “pip install tzdata” makes this work.") from e


def _face(d: datetime.datetime) -> Answer:
    h = d.hour % 12 or 12
    ko = f"{d.year}년 {d.month}월 {d.day}일 {'오전' if d.hour < 12 else '오후'} {h}시" + (f" {d.minute}분" if d.minute else "")
    return Answer(ko, f"{h}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'} on {d.date()}")


def _gap(x: datetime.timedelta) -> Answer:
    total = abs(int(x.total_seconds())) // 60
    h, m = divmod(total, 60)
    return Answer(" ".join(p for p in (f"{h}시간" if h else "", f"{m}분" if m else "") if p),
                  " ".join(p for p in (f"{h} hour{'' if h == 1 else 's'}" if h else "", f"{m} minutes" if m else "") if p))


def elsewhere(t: str) -> Optional[Answer]:
    if not _re(r"몇 ?시(?!간)|시간으로|시각|\btime\b").search(t) or not _re(_PLACE).search(t):
        return None
    korean = bool(_re(r"[가-힣]").search(t))
    rest = days.iso(t)
    day = None
    dated = _re(_DATE).search(rest)
    if dated:
        try:
            day = datetime.date(*map(int, dated.groups()))
        except ValueError:
            return Answer("그런 날짜는 없습니다. 날짜를 확인해 주세요.", "There is no such day. Please check the date.")
        rest = rest[:dated.start()] + " " * len(dated.group()) + rest[dated.end():]
    near = _re(r"오늘|내일|모레|어제|\b(?:today|tomorrow|yesterday)\b").search(rest)
    if near:
        rest = rest[:near.start()] + " " * len(near.group()) + rest[near.end():]
    at = _re(_CLOCK).search(rest)
    if at:
        clock = _clock(at)
        if clock is None:
            return None
        rest = rest[:at.start()] + " " * len(at.group()) + rest[at.end():]
    elif not near and not dated:
        clock = None
    else:
        return None
    found = list(_re(_PLACE).finditer(rest))
    left = _re(_PLACE).sub(" ", rest)
    if not 1 <= len(found) <= 2 or not (_FILL_KO if korean else _FILL_EN).fullmatch(left):
        return None
    for f in found:
        if f.group(1) in _WIDE:
            raise NeedsFact(f"{f.group(1)}에는 시간대가 여러 개 있습니다. {_WIDE[f.group(1)]}처럼 도시로 말씀해 주세요.",
                            f"There are several time zones there. Name a city, like {_WIDE[f.group(1)]}.")
    named = [_PLACES[f.group(1)] for f in found]
    assumed = Answer("", "")
    if len(named) == 1:
        first = at is not None and found[0].start() < at.start() and (korean or not _re(r"^(?:what(?:['’]s| is)? )?(?:the )?time ").search(t))
        if korean:
            other: Tuple[str, str, str] = _PLACES["한국"]
        else:
            other = ("", "이 컴퓨터", "this computer's time zone")
        named = [named[0], other] if first else [other, named[0]]
        if clock is not None:
            assumed = Answer(" 출발 시각은 한국 시간으로 보았습니다.", " I took the time you gave as the one on this computer.") if not first else Answer("", "")
    elif not korean and found[0].start() < (at.start() if at else 0) and _re(r"^(?:what(?:['’]s| is| will)?|tell me) .*\btime\b").search(t[:found[0].start()]):
        named.reverse()   # "what time is it in London when it is 9 am in Seoul"
    zones: List[Any] = [_zone_of(z) if z else None for z, _, _ in named]
    if named[0][0] == named[1][0]:
        return None
    now = datetime.datetime.now(datetime.timezone.utc)
    if clock is None:
        there = now.astimezone(zones[1])
        here = now.astimezone(zones[0])
    else:
        today = now.astimezone(zones[0]).date()
        if day is None:
            day = today + datetime.timedelta(_NEAR[near.group()] if near else 0)
        naive = datetime.datetime(day.year, day.month, day.day, *clock)
        here = naive.astimezone() if zones[0] is None else naive.replace(tzinfo=zones[0])
        there = here.astimezone(datetime.timezone.utc).astimezone(zones[1])
        if here.astimezone(datetime.timezone.utc).astimezone(zones[0]).replace(tzinfo=None) != naive:
            return Answer("그 시각은 서머타임이 시작되면서 건너뛴 시각이라 없습니다.", "That time does not exist: the clocks skip it when summer time begins.")
        if not dated and not near:
            assumed = Answer(assumed.ko + f" 날짜는 오늘({day})로 보았습니다.", assumed.en + f" I took the date as today, {day}.")
    ahead = (there.utcoffset() or datetime.timedelta()) - (here.utcoffset() or datetime.timedelta())
    face, gap = _face(there), _gap(ahead)
    _log.info("%s -> %s", here.isoformat(), there.isoformat())
    (_, from_ko, from_en), (_, to_ko, to_en) = named
    apart = Answer(f" {from_ko}보다 {gap.ko} {'빠릅니다' if ahead > datetime.timedelta() else '느립니다'}.", f" It is {gap.en} {'ahead of' if ahead > datetime.timedelta() else 'behind'} {from_en}.") if ahead \
        else Answer(f" {from_ko}과 시각이 같습니다." if (ord(from_ko[-1]) - 0xAC00) % 28 else f" {from_ko}와 시각이 같습니다.", f" It is the same time as {from_en}.")
    return Answer(f"{to_ko} 시간으로 {face.ko}입니다.{apart.ko}{assumed.ko}", f"It is {face.en} in {to_en}.{apart.en}{assumed.en}")


__all__ = ["elsewhere"]
