"""Several names and their values, said as two rows: "점심이랑 커피를 각각 13,000원, 5,000원으로", "set the quantity and the discount to 30 and 5".

The first name takes the first value, the second the second. This is the one place that pairs them, for the inputs of every spec
and the items of every list alike, for a correction and for a what-if. It is given a message whose names and numbers are replaced
by one mark each (goa.frames), so a digit inside a name ("1월") is no value here. When there are not as many values as names
nothing is guessed: `Rows.even` is False, and the one who stores asks."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

from .patterns import lazy

NAME, NUM = "[\ue100-\ue1ff]", "[\ue280-\ue37f]"
_EACH_KO = r"(?:각각|각자|순서대로|차례대로|차례로|순서대로 ?각각)"
_JOIN_KO = r"(?:(?:의)?\s?(?:값)?(?:이랑|랑|와|과|하고|이고|고|및|은|는|을|를|도)?\s?[,/·]?\s?(?:그리고\s)?)"
_JOIN_N_KO = r"%?\s?(?:이랑|랑|와|과|하고|이고|고|및|,|/|·|그리고)\s?(?:그리고\s)?"
_KO = lazy(rf"(?P<names>{NAME}(?:{_JOIN_KO}{NAME})+)(?:의)?\s?(?:값|둘 ?다|셋 ?다)?(?:은|는|이|가|을|를|도|만)?\s*(?P<each>{_EACH_KO})?(?:은|는)?\s?(?P<numbers>{NUM}(?:{_JOIN_N_KO}{NUM})*)(?P<p>%?)(?:씩)?\s?(?P<each2>{_EACH_KO})?")
_AND = r"(?:,? (?:and|&) |, |/|\s?&\s?| plus )(?:the |my |our |then )?"
_EN = lazy(rf"(?P<names>{NAME}(?:{_AND}{NAME})+)(?: both| values?)?(?P<by>(?: (?:to be|to|at|as|be|into|is|are|was|were|should be|should have been|must be|need to be|become|became|now|respectively))*)[ =:,]+(?P<numbers>{NUM}%?(?:{_AND}{NUM}%?)*)(?P<each>,? (?:respectively|in that order|each in order))?"
           rf"|(?P<numbers2>{NUM}%?(?:{_AND}{NUM}%?)+) (?:for|to|as) (?:the |my |our )?(?P<names2>{NAME}(?:{_AND}{NAME})+)(?P<each2>,? (?:respectively|in that order))?")


class Rows(NamedTuple):
    names: List[str]       # the marks of the names, in the order said
    numbers: List[str]     # the marks of the values
    before: str            # what is said before them, and after
    after: str
    ordered: bool          # "각각", "respectively" is said

    @property
    def even(self) -> bool:
        return len(self.names) == len(self.numbers)


def read(t: str) -> Optional[Rows]:
    """The two rows of `t`, when every name and every number in it is in them."""
    ko = bool(re.search("[가-힣]", t))
    m = (_KO if ko else _EN).search(t)
    if m is None:
        return None
    g = m.groupdict()
    names, numbers = re.findall(NAME, g["names"] or g.get("names2") or ""), re.findall(NUM, g["numbers"] or g.get("numbers2") or "")
    ordered = bool(g.get("each") or g.get("each2") or "respectively" in (g.get("by") or ""))
    if len(names) != len(re.findall(NAME, t)) or len(numbers) != len(re.findall(NUM, t)) or len(set(names)) != len(names) or len(numbers) < 2 and not ordered:
        return None
    if len(numbers) < 2:   # "A랑 B를 각각 3으로": the same for both
        return None
    return Rows(names, numbers, t[:m.start()], t[m.end():], ordered)


__all__ = ["Rows", "read"]
