"""A name of the work typed with one letter off: "견젹서", "수랑", "단까".

A word is read as a name only when the two sound or look alike in the way people mistype (ㅔ for ㅐ, ㅕ for ㅓ, ㄲ for ㄱ),
exactly one name there is comes out, and the word itself is none. The answer says how it was read."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterable, List, Sequence, Set, Tuple

from . import i18n, log, settled
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .inquiry import Job
    from .skills import Skill

_log = log.get("typos")

_LEADS, _VOWELS, _TAILS = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ", "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ", 28
_ALIKE = ("ㄱㄲㅋ", "ㄷㄸㅌ", "ㅂㅃㅍ", "ㅅㅆ", "ㅈㅉㅊ", "ㅐㅔㅖㅒ", "ㅏㅑ", "ㅓㅕ", "ㅗㅛ", "ㅜㅠ", "ㅙㅚㅞ", "ㅡㅜ", "ㅢㅣ")
# Words of their own that are one letter off a name.
_WORDS = frozenset(("가게", "수당", "수령", "개인", "사게", "세게", "이세", "대차", "시게", "단기", "단가", "수기", "인원", "이전", "기관", "재고", "제고", "세재", "세제", "이율", "비옹", "지금", "지급"))
_WORD = lazy(r"[가-힣]{2,10}|[a-z]{6,20}")
_JOSA = lazy(r"(?:은|는|이|가|을|를|의|에|도|만|로|으로|랑|이랑|와|과|부터|까지|에서|이야|야|요)$")


def _alike(a: str, b: str) -> bool:
    return any(a in g and b in g for g in _ALIKE)


def one_off(a: str, b: str) -> bool:
    """Whether two words of the same length differ in one letter of one syllable, one that is easily mistyped."""
    if len(a) != len(b) or a == b:
        return False
    odd = [(x, y) for x, y in zip(a, b) if x != y]
    if len(odd) != 1 or not all("가" <= c <= "힣" for c in odd[0]):
        return False
    x, y = (ord(c) - 0xAC00 for c in odd[0])
    lead, vowel, tail = (x // 588, y // 588), (x % 588 // 28, y % 588 // 28), (x % _TAILS, y % _TAILS)
    if tail[0] != tail[1]:
        return False
    if lead[0] == lead[1]:
        return _alike(_VOWELS[vowel[0]], _VOWELS[vowel[1]])
    return vowel[0] == vowel[1] and _alike(_LEADS[lead[0]], _LEADS[lead[1]])


def _one_off_en(a: str, b: str) -> bool:
    """One letter left out or doubled, or two changed places: "invioce", "quantitty". A plural is no typo."""
    if len(b) < 6 or a in (b + "s", b + "d", b[:-1]) or a[0] != b[0]:
        return False
    if len(a) == len(b):
        odd = [i for i in range(len(a)) if a[i] != b[i]]
        return len(odd) == 2 and odd[1] == odd[0] + 1 and a[odd[0]] == b[odd[1]] and a[odd[1]] == b[odd[0]]
    long, short = (a, b) if len(a) > len(b) else (b, a)
    if len(long) != len(short) + 1:
        return False
    i = next((i for i in range(len(short)) if long[i] != short[i]), len(short))
    return long[i + 1:] == short[i:] and (len(a) < len(b) or i > 0 and long[i] == long[i - 1])


def _names(skill: "Skill") -> Set[str]:
    """The names a message may call the values of `skill` by, one word each."""
    if not isinstance(skill, SpecSkill):
        return set()
    out = {w.lower() for item in [*skill.inputs, *skill.work.values()] for n in skill.names(item["id"]) for w in [n, *n.split()]}
    out |= {k.lower() for i in skill.inputs for k in i.get("keywords", ())}
    return {w for w in out if len(w) > 1 and " " not in w}


def _fixed(text: str, names: Iterable[str], known: Set[str]) -> Tuple[str, List[Tuple[str, str]]]:
    names, out, said, last = set(names), [], [], 0
    low = text.lower()
    for m in _WORD.finditer(low):
        word = m.group()
        stem = word if word in names else _JOSA.sub("", word) or word
        for w in dict.fromkeys((word, stem, stem[:-1] if stem[-1:] == "서" else stem)):  # "견적서" is "견적"
            if len(w) < 2 or w in _WORDS or w in known or any(w.startswith(k) for k in known if len(k) > 1):
                break
            near = {n for n in names if (_one_off_en if w.isascii() else one_off)(w, n)}
            if len(near) == 1:
                name = near.pop()
                out += [text[last:m.start()], name]
                last = m.start() + len(w)
                said.append((text[m.start():last], name))
                break
    return "".join([*out, text[last:]]), said


def fix(text: str, skills: Sequence["Skill"], jobs: Sequence["Job"], lang: str) -> Tuple[str, List[str]]:
    """`text` with its mistyped names put right, and what the answer says about it."""
    if len(text) > 400:
        return text, []
    triggers = {w for s in skills for w in getattr(s, "triggers", ()) if " " not in w}
    said: List[Tuple[str, str]] = []
    out = text
    if not any(isinstance(s, SpecSkill) for s in settled.owners(skills, text)):
        out, said = _fixed(text, triggers, triggers | {n for j in jobs for n in _names(j.skill)})
    about = {s.name: s for s in [*settled.owners(skills, out), *(j.skill for j in jobs)]}
    names = {n for s in about.values() for n in _names(s)}
    if names:
        out, more = _fixed(out, names, names | triggers)
        said += more
    if not said:
        return text, []
    _log.info("read as names of the work: %s", said)
    ko = i18n.template_lang(lang) == "ko"
    return out, [f"‘{a}’은(는) ‘{b}’로 읽었습니다.".replace("은(는)", i18n.josa(a, "은/는")[len(a):]).replace(f"‘{b}’로", f"‘{b}’" + i18n.josa(b, "으로/로")[len(b):]) if ko else
                 f"I read “{a}” as “{b}”." for a, b in dict.fromkeys(said)]
