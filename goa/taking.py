"""Who does a message when a model is connected: GOA itself, or the model."""
from __future__ import annotations

import re

from . import settled, speech
from .patterns import lazy

# Something is asked for besides the change: a text to write, a list to make, a question.
_MORE = lazy(r"[?？]|추천|정리|요약|작성|만들|(?:짜|써|찾아|알아봐|골라|그려|보내) ?(?:줘|주세요)|알려|보여|조사|비교|번역|설명"
             r"|\b(?:write|draft|make an?|create|find|compare|summari[sz]e|recommend|list|plan|show|tell|explain|suggest|send|translate)\b", re.IGNORECASE)


def only_corrects(text: str) -> bool:
    """Whether `text` asks for nothing but the new values it says."""
    return len(text) <= 300 and not _MORE.search(text)


_AGAIN = lazy(r"다시|재시도|이어서|계속|마저|한 ?번 ?더|\b(?:again|retry|try|continue|carry on|go on|once more|please)\b", re.IGNORECASE)
_ASKING = lazy(r"해 ?(?:줘|주세요|봐|보자|줄래)|부탁(?:해|합니다)?|\bit\b|\bthat\b")


def repeats(text: str, earlier: str) -> bool:
    """Whether `text` sends `earlier` again: the same words but for "again", or nothing but "try again"."""
    said = lambda t: set(re.findall(r"\w+", _AGAIN.sub(" ", t.lower())))  # noqa: E731
    new, old = said(text), said(earlier)
    if not _ASKING.sub(" ", _AGAIN.sub(" ", text.lower())).strip(" .!?~,") and _AGAIN.search(text):
        return True
    return bool(new) and len(new & old) * 10 >= 7 * max(len(new), len(old))
