"""Language detection, the plain-text CLI notices and small locale helpers (Korean particles, ordinals, money)."""
from __future__ import annotations

import locale
import os
import re

SUPPORTED = ("en", "ko")


def detect(explicit: str = "") -> str:
    """GOA_LANG > explicit > system locale. Unknown languages render with English templates;
    an online LLM still writes the answer in that language."""
    for cand in (explicit, os.environ.get("GOA_LANG", ""), os.environ.get("LC_ALL", ""),
                 os.environ.get("LANG", ""), (locale.getlocale()[0] or "")):
        if cand:
            return cand.split(".")[0].split("_")[0].split("-")[0].lower() or "en"
    return "en"


def template_lang(lang: str) -> str:
    base = (lang or "").split(".")[0].split("_")[0].split("-")[0].lower()
    return base if base in SUPPORTED else "en"


# What the plain-text front ends (`goa chat`, `goa ask`) say about a clarifying question that still waits for a
# reply. The request number stands in the label next to it (`? R2`), so the sentences only point at the question.
NOTICES = {
    "reply_next": {"en": "Your next message answers this question.",
                   "ko": "다음 메시지가 이 질문의 답변으로 쓰입니다."},
    "reply_taken": {"en": "Your message answers this question: {question}",
                    "ko": "이 메시지가 이 질문의 답변으로 쓰입니다: {question}"},
    # the question was just printed as an interim answer in the same run, so the notice only points up at it
    "reply_above": {"en": "Your next message answers the question above.",
                    "ko": "다음 메시지가 위 질문의 답변으로 쓰입니다."},
}


def notice(key: str, lang: str, **values: str) -> str:
    """A CLI notice in `lang`; languages without a template read the English one."""
    return NOTICES[key][template_lang(lang)].format(**values)


def _has_batchim(word: str) -> bool:
    for ch in reversed(word.strip()):
        if "가" <= ch <= "힣":
            return (ord(ch) - 0xAC00) % 28 != 0
        if ch.isdigit():
            return ch in "013678"
        if ch.isalpha():
            return ch.lower() in "lmnr"
    return False


def _ends_in_rieul(word: str) -> bool:
    for ch in reversed(word.strip()):
        if "가" <= ch <= "힣":
            return (ord(ch) - 0xAC00) % 28 == 8
        if ch.isdigit():
            return ch in "178"
        if ch.isalpha():
            return ch.lower() in "lr"
    return False


def josa(word: str, pair: str) -> str:
    """josa('회의', '은/는') -> '회의는'. 으로/로 takes 로 after ㄹ too: josa('서울', '으로/로') -> '서울로'."""
    a, b = pair.split("/")
    core = re.sub(r"(?<=[가-힣])\s?\([^()]*\)$", "", word)  # "소득세(3%)를": read without what the brackets add
    batchim = not core.endswith("%") and _has_batchim(core) and not (pair == "으로/로" and _ends_in_rieul(core))
    return word + (a if batchim else b)


def ordinal(n: int, lang: str) -> str:
    if lang == "ko":
        names = ["첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열"]
        return (names[n - 1] if 0 < n <= len(names) else str(n)) + " 번째"
    names = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]
    return names[n - 1] if 0 < n <= len(names) else f"{n}th"


def money(won: int, lang: str) -> str:
    if lang == "ko":
        return f"{won // 10000}만원" if won % 10000 == 0 else f"{won:,}원"
    return f"₩{won:,}"


def number(v) -> str:
    """A number as an answer shows it: thousands commas, and at most two decimals (four digits below 1)."""
    if isinstance(v, int):
        return f"{v:,}"
    if not abs(v) < float("inf"):  # never shown: a result that is not finite is not confirmed
        return "?"
    text = f"{v:,.2f}" if abs(v) >= 1 else f"{v:.4f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def join(items, lang: str) -> str:
    items = list(items)
    if lang == "ko" or len(items) < 2:
        return ", ".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]
