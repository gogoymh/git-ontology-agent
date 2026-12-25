"""Korean number words: "스무 개" is 20, "만오천원" is 15,000, "1억 오천만원" ends in 50,000,000.

A word is a number only when something says so: the thing it counts right after it ("스무 개", "만오천원"), or, for one
of two syllables or more with a scale in it, the end of what it says ("단가 만오천으로"). "이 개월", "한 번", "만일" and
"이천으로 이사" name no number. "수십 명", "몇백 개" and "스물몇 명" name no single one: they are read as said but unreadable."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

_DIGIT = {c: i for i, c in enumerate("일이삼사오육칠팔구", 1)}
_SMALL = {"십": 10, "백": 100, "천": 1000}
_BIG = {"만": 10 ** 4, "억": 10 ** 8}
_ONES = {"하나": 1, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7,
         "여덟": 8, "아홉": 9}
_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50, "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}

_COUNTED = (r"개월|개|명|건|대|편|회|시간|주(?![가-힣]{2}|년|말|일|소|변|문|간|로)|인분|인승|층|세션|좌석|박스|세트|킬로|km")
_NATIVE = re.compile(rf"(?<![가-힣\d])([일이삼사오육칠팔구]?백)?((?:{'|'.join(_TENS)})?(?:{'|'.join(_ONES)})?)"
                     rf"(?=\s?(?:{_COUNTED}|살|달))")
_SINO = re.compile(r"(?:(?<![가-힣\d])|(?<=\d[만억]))[일이삼사오육칠팔구십백천만억]{1,24}(?:\s[일이삼사오육칠팔구십백천만]{2,20})?")
_SINO_UNIT = re.compile(rf"\s?(?:원|won|krw|달러|유로|퍼센트|프로(?![가-힣]{{2}})|%|㎡|년|일(?![가-힣]{{2}})|{_COUNTED})")
_SINO_END = re.compile(r"(?:으로|로|이고|이면|이라면|에서|까지|을|를|은|는|이야|입니다)?\s*(?:$|[\s,.;!?])")
_VAGUE = re.compile(r"(?<![가-힣])(?:(?:몇|수)\s?[십백천만억]+|(?:열|스물|서른|마흔|쉰|[이삼사오육칠팔구]?십)\s?몇)(?=\s?(?:원|"
                    + _COUNTED + "))")


class Word(NamedTuple):
    start: int
    end: int
    value: Optional[int]   # None: said, but no single number
    scale: str             # the last scale word in it ("천" in "만오천")


def sino(word: str) -> Optional[int]:
    """The number a Sino-Korean word writes, or None when it is no well-formed one."""
    total = section = digit = 0
    last_small, last_big = 10 ** 4, 10 ** 12
    for ch in word.replace(" ", ""):
        if ch in _DIGIT:
            if digit:
                return None
            digit = _DIGIT[ch]
        elif ch in _SMALL:
            if _SMALL[ch] >= last_small:
                return None
            last_small = _SMALL[ch]
            section, digit = section + (digit or 1) * last_small, 0
        else:
            if _BIG[ch] >= last_big or (not section and not digit and last_big != 10 ** 12):
                return None
            last_big = _BIG[ch]
            total, section, digit, last_small = total + (section + digit or 1) * last_big, 0, 0, 10 ** 4
    return total + section + digit


def find(t: str) -> List[Word]:
    """Every Korean number word in `t`, in order, none overlapping another."""
    out = [Word(m.start(), m.end(), None, "") for m in _VAGUE.finditer(t)]
    for m in _NATIVE.finditer(t):
        hundreds, rest = m.group(1), m.group(2)
        if not rest:
            continue
        tens = next((w for w in _TENS if rest.startswith(w)), "")
        value = _TENS.get(tens, 0) + _ONES.get(rest[len(tens):], 0) + (sino(hundreds) or 0 if hundreds else 0)
        out.append(Word(m.start(), m.end(), value, ""))
    for m in _SINO.finditer(t):
        word, end = m.group(), m.end()
        if t[max(0, m.start() - 2):m.start()].rstrip()[-1:].isdigit():  # "200 만": the scale of the digits before it
            continue
        unit = _SINO_UNIT.match(t, end)
        if not unit and " " in word:  # "이천 이사": only its first word may be one
            word = word.split(" ")[0]
            end = m.start() + len(word)
            unit = _SINO_UNIT.match(t, end)
        if not unit and len(word) > 1 and word[-1] == "일":  # "십일" + "로": eleven or ten days
            continue
        if word in ("만일", "일일") or not unit and (len(word) < 2 or word in ("이천", "만이", "천만") or not re.search(
                "[십백천만억]", word) or not _SINO_END.match(t, end)):
            continue
        if len(word) == 1 and word in _DIGIT and not re.match(r"\s?(?:퍼센트|프로|%|원)" if word == "이" else
                                                              r"\s?(?:퍼센트|프로|%|원|개월|년|인분|층)", t[end:end + 4]):
            continue
        value = sino(word)
        if value is not None:
            out.append(Word(m.start(), end, value, next((c for c in reversed(word) if c in "천만억"), "")))
    out.sort()
    kept: List[Word] = []
    for w in out:
        if not kept or w.start >= kept[-1].end:
            kept.append(w)
    return kept


_EN = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen"
                                  " seventeen eighteen nineteen".split(), 1)}
_EN_TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_EN_BIG = {"hundred": 100, "thousand": 1000, "million": 10 ** 6}
_EN_WORD = "|".join([*_EN, *_EN_TENS, *_EN_BIG])
_EN_RUN = re.compile(rf"\b(?:{_EN_WORD})(?:(?:[\s-]+(?:and\s+)?)(?:{_EN_WORD})){{0,8}}\b")
_EN_COUNTED = re.compile(r"[\s-](?:units?|pcs|pieces|items|people|guests|persons?|attendees|employees|staff|seats?|users|licenses|learners|students|hires"
                         r"|engineers|developers|posts|articles|sessions|boxes|coats?|riders|passengers|percent|won|krw|dollars|years?|months?|weeks?|days?|hours?|k?m)\b")


def find_en(t: str) -> List[Word]:
    """English number words that count something ("thirty units", "two hundred and fifty won"), in order. "one" alone is
    mostly no amount ("one more thing"), so it is left."""
    out = []
    for m in _EN_RUN.finditer(t):
        words = [w for w in re.split(r"[\s-]+", m.group()) if w != "and"]
        if words == ["one"] or words[0] in _EN_BIG or not (_EN_COUNTED.match(t, m.end()) or re.search(r"\b(?:to|make (?:it|that|them))\s$", t[:m.start()]) and re.match(
                r"\s*(?:[.!,]|$|please)", t[m.end():])):
            continue
        total = part = 0
        for w in words:
            if w in _EN_BIG:
                part = (part or 1) * _EN_BIG[w]
                if w != "hundred":
                    total, part = total + part, 0
            else:
                part += _EN.get(w) or _EN_TENS[w]
        out.append(Word(m.start(), m.end(), total + part, ""))
    return out
