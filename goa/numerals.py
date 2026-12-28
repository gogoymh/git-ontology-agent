"""Korean number words: "스무 개" is 20, "만오천원" is 15,000, "1억 오천만원" ends in 50,000,000.

A word is a number only when something says so: the thing it counts right after it ("스무 개", "만오천원"), or, for one
of two syllables or more with a scale in it, the end of what it says ("단가 만오천으로"). "이 개월", "한 번", "만일" and
"이천으로 이사" name no number. "수십 명", "몇백 개" and "스물몇 명" name no single one: they are read as said but unreadable."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

from .patterns import lazy

_DIGIT = {c: i for i, c in enumerate("일이삼사오육칠팔구", 1)}
_SMALL = {"십": 10, "백": 100, "천": 1000}
_BIG = {"만": 10 ** 4, "억": 10 ** 8}
_ONES = {"하나": 1, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7,
         "여덟": 8, "아홉": 9}
_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50, "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}

_COUNTED = (r"개월|개|명|건|대|편|회|시간|주(?![가-힣]{2}|년|말|일|소|변|문|간|로)|인분|인승|층|세션|좌석|박스|세트|킬로|km")
_NATIVE = lazy(rf"(?<![가-힣\d])([일이삼사오육칠팔구]?백)?((?:{'|'.join(_TENS)})?(?:{'|'.join(_ONES)})?)"
                     rf"(?=\s?(?:{_COUNTED}|살|달))")
_SINO = lazy(r"(?:(?<![가-힣\d])|(?<=\d[만억]))[일이삼사오육칠팔구십백천만억]{1,24}(?:\s(?:[일이삼사오육칠팔구십백천만]{2,20}|(?<![이일]\s)[십백천만]|[일이삼사오육칠팔구](?=\s?[십백천만]))){0,4}")
_SINO_UNIT = lazy(rf"\s?(?:원|won|krw|달러|유로|퍼센트|프로(?![가-힣]{{2}})|%|㎡|년|일(?![가-힣]{{2}})|{_COUNTED})")
_SINO_END = lazy(r"(?:으로|로|이고|이면|이라면|에서|까지|을|를|은|는|이야|입니다)?\s*(?:$|[\s,.;!?])")
_VAGUE = lazy(r"(?<![가-힣])(?:(?:몇|수)\s?[십백천만억]+|(?:열|스물|서른|마흔|쉰|[이삼사오육칠팔구]?십)\s?몇)(?=\s?(?:원|"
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
        if unit and " " in word and sino(word) is None:  # "만 오천 칠천원": no one number, and its end alone would be a wrong one
            out.append(Word(m.start(), end, None, ""))
            continue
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
_EN_RUN = lazy(rf"\b(?:{_EN_WORD})(?:(?:[\s-]+(?:and\s+)?)(?:{_EN_WORD})){{0,8}}\b")
_EN_COUNTED = lazy(r"[\s-](?:units?|pcs|pieces|items|people|guests|persons?|attendees|employees|staff|seats?|users|licenses|learners|students|hires"
                         r"|engineers|developers|posts|articles|sessions|boxes|coats?|riders|passengers|percent|won|krw|dollars|years?|months?|weeks?|days?|hours?|k?m)\b")


def find_en(t: str) -> List[Word]:
    """English number words that count something ("thirty units", "two hundred and fifty won"), in order. "one" alone is
    mostly no amount ("one more thing"), so it is left."""
    out = []
    for m in _EN_RUN.finditer(t):
        words = [w for w in re.split(r"[\s-]+", m.group()) if w != "and"]
        if words == ["one"] or words[0] in _EN_BIG or not (_EN_COUNTED.match(t, m.end()) or re.search(r"\b(?:to|make (?:it|that|them)|(?:quantity|count|discount|guests?|people|headcount)(?: is| of|:)?)\s$", t[:m.start()], re.IGNORECASE) and re.match(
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


# --- digits and number words together ----------------------------------------------------------------------------------------
_DIGITS = r"\d+(?:,\d{3})*(?:\.\d+)?"
_PLACE = {"십": 10, "백": 100, "천": 1000}
_MYRIAD = {"만": 10 ** 4, "억": 10 ** 8, "조": 10 ** 12}
_COUNT = (rf"(?:원|won|krw|달러|유로|퍼센트|프로(?![가-힣]{{2}})|%|㎡|년|일(?![가-힣]{{2}})|층|장|권|잔|병|곳|통|벌|켤레|마리|그루|{_COUNTED})")
# "3천5백", "2백", "1억2천만5천", "2만3천 5백": digits with a scale word after each.
_MIXED = lazy(rf"(?<![\w.,])(?P<n>{_DIGITS}\s?[십백천]?[만억조]?(?:\s?(?:\d+[십백천][만억조]?|\d+[만억]|(?<=[십백천만억조])\d{{1,4}}))*)(?=\s?{_COUNT}|\s*(?:$|[\s,.;:!?)*+/×÷=-])"
                    r"|(?:으로|로|이고|이면|이라면|에서|까지|을|를|은|는|이야|입니다|짜리|씩))")
_STEP = lazy(rf"({_DIGITS})\s?([십백천]?)([만억조]?)\s?")
_NEEDS = lazy(r"\d\s?(?:[십백](?![만])|조)|[만억천]\s?\d+")
_DOZEN = lazy(rf"(?<![\w가-힣])(?:(?P<n>{_DIGITS})|(?P<w>한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|반))\s?(?:다스|타스)(?!\w{{2}})")
_DOZEN_EN = lazy(rf"(?<![\w.])(?:(?P<n>{_DIGITS})|(?P<w>half a|a|one|two|three|four|five|six|ten))\s+dozen\b(?!s| of the)(?:\s+of\b)?", re.IGNORECASE)
_POWER = lazy(r"(?<![\w.,])(\d{1,9}(?:\.\d{1,9})?)e([+-]?\d{1,2})(?![a-z0-9_]|\.\d)", re.IGNORECASE)
_HALF = {"반": 0.5, "half a": 0.5, "a": 1, **{k: _ONES.get(k, 0) for k in _ONES}, "열": 10, **_EN}
_LEFT = lazy(rf"\s?(?:[십백천만억조]+(?=\s?{_COUNT}|\s*$|[\s,.;:!?)]|으로|로)|e[+-]?\d)", re.IGNORECASE)
LIMIT = 10 ** 15    # a number over this is left as it is written, so what reads it says that it is too large


def _written(x: float) -> str:
    y = round(x, 9)
    return str(int(y)) if y == int(y) else repr(y)


def _mixed(m: "re.Match[str]") -> str:
    text = m.group("n")
    if not _NEEDS.search(text) and len(re.findall(r"[만억조]", text)) < 2:
        return m.group()  # "3천만", "2만": every reader knows these
    total = section = 0.0
    last_small, last_big, at = 10 ** 4, 10 ** 16, 0
    for s in _STEP.finditer(text):
        n, small, big = float(s.group(1).replace(",", "")), s.group(2), s.group(3)
        if s.start() != at or s.group(1) != s.group(1).lstrip("0") and n:
            return m.group()
        at = s.end()
        unit = _PLACE.get(small, 1)
        if unit >= last_small or section and n * unit >= last_small:
            return m.group()
        section, last_small = section + n * unit, unit
        if big:
            if _MYRIAD[big] >= last_big or not section:
                return m.group()
            last_big = _MYRIAD[big]
            total, section, last_small = total + section * last_big, 0.0, 10 ** 4
        elif section >= last_big:
            return m.group()
    if at != len(text) or total + section > LIMIT:
        return m.group()
    return _written(total + section) + (" " if text != text.rstrip() else "")


def _dozen(m: "re.Match[str]") -> str:
    n = float(m.group("n").replace(",", "")) if m.group("n") else _HALF[m.group("w").lower()]
    return _written(n * 12) + ("개" if "가" <= m.group()[-1] <= "힣" else "")


def _power(m: "re.Match[str]") -> str:
    x = float(f"{m.group(1)}e{m.group(2)}")
    return _written(x) if 1e-6 <= x <= LIMIT or not x else m.group()


_DOTTED = lazy(r"(?<![\w.,])[1-9]\d{0,2}(?:\.\d{3}){1,4}(?=\s?(?:원|won\b|krw\b))|(?<=₩)[1-9]\d{0,2}(?:\.\d{3}){1,4}(?![\d.])", re.IGNORECASE)


def dotted(text: str) -> List[str]:
    """The amounts of won written with a dot between thousands ("16.000원"): won have no fraction, so nothing else is meant."""
    return [m.group() for m in _DOTTED.finditer(text)]


_SHORT_TENS = lazy(r"(\d억)\s?([1-9])천(?!\s?[\d백십만원])")   # "1억2천" is said for 1억 2천만


def digits(text: str) -> str:
    """`text` with the numbers no single run of digits and one scale word writes as plain digits: "3천5백원" is "3500원",
    "한 다스" is "12개" and "1e3" is "1000". One this cannot be sure of stays as it is written."""
    if not re.search(r"\d", text) and not re.search(r"다스|타스|dozen", text, re.IGNORECASE):
        return text
    text = _SHORT_TENS.sub(r"\1 \2천만", text)
    out = _DOTTED.sub(lambda m: m.group().replace(".", ","), _POWER.sub(_power, text))
    if re.search(r"다스|타스|dozen", out, re.IGNORECASE):
        out = _DOZEN_EN.sub(_dozen, _DOZEN.sub(_dozen, out))
    return _MIXED.sub(_mixed, out) if re.search(r"\d\s?[십백천만억조]", out) else out


_MORE_COUNTED = r"(?:표|병|봉지|통|팩|상자|장|권|마리|잔|자루|벌|켤레|그루|캔|포기|송이|판|점|채|묶음|다발|롤|쌍|곳)"
_NATIVE_MORE = lazy(rf"(?<![가-힣\d])((?:{'|'.join(_TENS)})?(?:{'|'.join(_ONES)})?)(?=\s?{_MORE_COUNTED}(?!\s?중))")


def _native(m: "re.Match[str]") -> str:
    tens = next((w for w in _TENS if m.group(1).startswith(w)), "")
    return str(_TENS.get(tens, 0) + _ONES.get(m.group(1)[len(tens):], 0)) if m.group(1) else ""


def plain(text: str) -> str:
    """`text` with every number it writes, in words or mixed, as digits: "의자 네 개, 만오천원" is "의자 4 개, 15000원"."""
    text = digits(text)
    for w in reversed(find(text) if re.search(r"[가-힣]", text) else find_en(text)):
        if w.value is not None:
            text = text[:w.start] + str(w.value) + text[w.end:]
    return _NATIVE_MORE.sub(_native, text)


def goes_on(t: str, end: int) -> bool:
    """Whether the number that ends at `end` is only the front part of what is written ("3백" read up to "3")."""
    return _LEFT.match(t, end) is not None
