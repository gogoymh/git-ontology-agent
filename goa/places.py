"""A trip to a place there is no timetable or hotel data for ("제주도 여행 계획 짜줘").

The offline trip planner knows a few cities. A request for any other is answered with the name of that place and what is
missing; no other city takes its place."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, List, Optional

from . import http, i18n, inquiry, log, notes, settled
from .patterns import lazy
from .skills import _TRIP, CITIES

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("places")

_KO = ("제주", "서귀포", "강릉", "속초", "춘천", "원주", "평창", "동해", "삼척", "양양", "인천", "수원", "성남", "용인", "고양", "파주", "가평", "대전", "세종", "청주", "충주", "천안", "공주", "부여", "태안",
       "광주", "전주", "군산", "여수", "순천", "목포", "담양", "나주", "울산", "창원", "통영", "거제", "진주", "김해", "남해", "포항", "경주", "안동", "구미", "문경", "울릉", "독도",
       "도쿄", "오사카", "교토", "후쿠오카", "삿포로", "오키나와", "나고야", "베이징", "상하이", "홍콩", "마카오", "타이베이", "대만", "방콕", "다낭", "하노이", "호치민", "나트랑", "세부", "발리", "싱가포르",
       "괌", "사이판", "하와이", "뉴욕", "보스턴", "시애틀", "샌프란시스코", "로스앤젤레스", "라스베이거스", "토론토", "밴쿠버", "런던", "파리", "로마", "베를린", "뮌헨", "프랑크푸르트", "바르셀로나", "마드리드",
       "프라하", "빈", "취리히", "이스탄불", "두바이", "시드니", "멜버른", "일본", "중국", "미국", "영국", "프랑스", "독일", "이탈리아", "스페인", "베트남", "태국", "유럽")
_EN = ("jeju", "gangneung", "sokcho", "incheon", "suwon", "daejeon", "gwangju", "jeonju", "yeosu", "ulsan", "gyeongju", "pohang", "tokyo", "osaka", "kyoto", "fukuoka", "sapporo", "beijing", "shanghai",
       "hong kong", "taipei", "bangkok", "hanoi", "singapore", "guam", "hawaii", "new york", "boston", "seattle", "san francisco", "los angeles", "chicago", "toronto", "vancouver", "london", "paris",
       "rome", "berlin", "munich", "barcelona", "madrid", "prague", "vienna", "zurich", "istanbul", "dubai", "sydney", "melbourne")
_PLACE = lazy(rf"(?<![가-힣])(?P<ko>{'|'.join(sorted(_KO, key=len, reverse=True))})(?=도(?:로|에|를)?\s|시(?:로|에)?\s|으로|로|에|은|는|을|를|이|가|행|\s|$)|\b(?P<en>{'|'.join(_EN)})\b")
_GOES = lazy(_TRIP + r"|가(?:는|려|고 ?싶|자|기로)|숙소|호텔|기차|항공|비행기|휴가|\bhotels?\b|\bflights?\b|\bvisit\b")
_PLAN = lazy(r"계획|일정|짜|잡아|예약|추천|준비|가(?:려|고 ?싶|자|기로)|바꿔|바꾸|변경|\b(?:plan|book|arrange|schedule|prepare|itinerary|change|switch|make)\b")


def named(text: str) -> str:
    """The place without data that `text` plans a trip to, as it is written, or ""."""
    t = text.lower()
    m = _PLACE.search(t) if len(t) < 400 and _PLAN.search(t) else None
    if m is None or any(n in t for c in CITIES.values() for n in c["names"]):
        return ""
    return text[m.start():m.end()]


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    place = named(text)
    if not place or not (a.llm.offline or getattr(http.transport, "demo_data", False)):  # a real model knows more places than the demo data
        return None
    trip = next((t for t in a.open_tasks() if t.skill.name == "trip"), None)
    held = trip is not None or a.repo.read_state("main").get("trip.city") is not None
    if not _GOES.search(text.lower()) and not (held and re.search(r"(?:으로|로|to)", text.lower())):
        return None
    if any(s.name != "trip" for s in settled.owners(a.skills, text)):
        return None  # a quote or a budget that only mentions the place
    say = inquiry._Words(a.lang)
    _log.info("req.%d: no data for %s, nothing planned", n, place)
    said = say(f"{i18n.josa(place, '은/는')} 열차 시간표와 숙소 자료가 없어 일정을 만들지 않았습니다. 다른 도시 자료로 대신 채우지도 않았습니다."
               + (" 지금 일정은 그대로입니다." if held else " 인원, 박 수, 1박 요금, 교통비를 알려 주시면 경비는 계산해 드립니다."),
               f"I have no timetable or hotel data for {place}, so I planned nothing and used no other city in its place."
               + (" The plan there is stays as it is." if held else " Tell me the people, nights, the price of a night and the fares and I can work out the cost."))
    return notes.tell(a, text, n, "place", said)
