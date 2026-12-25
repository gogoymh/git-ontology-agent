"""Messages that say what must not change: "수량을 30으로 바꾸지 마", "keep the budget as it is".

`read` is asked once, before anything reads a value out of a message, so every skill is covered by the same look. It tells
a message that only forbids or keeps (nothing is changed), one that forbids one thing and asks for another ("수량은 그대로
두고 단가를 2만원으로": only the rest is left to read), and one that can be meant either way ("바꾸지 않으면 안 돼")."""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple

KEEP, EDIT, UNSURE, NONE = "keep", "edit", "unsure", ""


class Read(NamedTuple):
    kind: str            # KEEP, EDIT, UNSURE or NONE
    text: str            # what is left to read (EDIT), else the message
    kept: List[str]      # the clauses that forbid or keep


# What a change is called right before its negation: "바꾸(지 마)", "변경하(지 마)".
_KO_CHANGE = (r"(?:바꾸|바뀌|고치|올리|내리|늘리|늘이|줄이|낮추|높이|깎|건드리|건들|손대|손 ?대|움직이|옮기|덮어쓰"
              r"|(?:변경|수정|정정|조정|조절|설정|갱신|업데이트|인상|인하|추가|반영|적용|취소|삭제|제거|중단|중지)(?:을|를)? ?하|지우|없애|멈추|그만두|빼)")
_KO_THIS = r"(?:(?:으로|로|게) ?하|(?:으로|로) ?(?:맞추|잡|두|정하))"      # "30으로 하지 마"
_NOT = r"지(?:는|를|도|좀)? ?"
_KO_DOUBLE = re.compile(rf"{_KO_CHANGE}{_NOT}(?:않|안)[가-힣]{{0,3}} ?(?:안|못|말)|안 ?{_KO_CHANGE}[가-힣]{{0,3}} ?안 ?[돼되된]"
                        rf"|{_KO_CHANGE}{_NOT}(?:않|못)[가-힣]{{0,4}} ?(?:곤란|큰일|문제)"
                        rf"|{_KO_CHANGE}{_NOT}말(?:라는|란) ?(?:게|건|것|말|뜻|얘기)[가-힣]{{0,2}} ?아니"
                        rf"|(?:바꾸면|고치면|(?:변경|수정)하면|올리면|내리면|늘리면|줄이면|하면) ?안 ?(?:돼|되|될)[가-힣]{{0,4}} ?[?？]")
_KO_FORBID = re.compile(
    rf"(?:{_KO_CHANGE}|{_KO_THIS}){_NOT}(?:마|말(?!라는|란)|않(?:아도|았으면|고|기로|게|는 ?게|을래|을게|겠))"
    rf"|(?:바꾸|고치|올리|내리|늘리|줄이|낮추|높이|건드리|(?:변경|수정|조정)하)(?:면|시면) ?안 ?(?:돼|되|된|됩|될)"
    rf"|(?:바꿔|고쳐|올려|내려|늘려|줄여|건드려|(?:변경|수정|조정)해)(?:선|서는) ?안 ?(?:돼|되|된|됩)"
    rf"|(?<![가-힣])안 ?(?:바꿔도|고쳐도|올려도|내려도|늘려도|줄여도|건드려도|(?:변경|수정)해도) ?(?:돼|되|된|됩|괜찮)"
    rf"|(?:바꿀|고칠|올릴|내릴|늘릴|줄일|(?:변경|수정)할) ?필요(?:는|가|도)? ?없"
    rf"|(?:변경|수정|정정) ?(?:은|는)? ?(?:금지|불가)")
_KO_KEEP = re.compile(r"그대로 ?(?:둬|두(?!었|셨)|놔|놓(?!았)|유지|있|가(?![가-힣])|하(?:고|자)|해(?![가-힣]?석)|냅)|(?:내버려|놔) ?(?:둬|두)"
                      r"|유지 ?(?:해|하(?:고|면서|되|자)|시켜)|그대로(?:요|만)?[\s,.!]*$")
_EN_VERB = (r"(?:chang(?:e|ing)|set(?:ting)?|rais(?:e|ing)|lower(?:ing)?|increas(?:e|ing)|decreas(?:e|ing)|reduc(?:e|ing)"
            r"|cut(?:ting)?|alter(?:ing)?|modify(?:ing)?|updat(?:e|ing)|touch(?:ing)?|edit(?:ing)?|adjust(?:ing)?"
            r"|switch(?:ing)?|mov(?:e|ing)|replac(?:e|ing)|correct(?:ing)?|cancel(?:l?ing)?|stop(?:ping)?|delet(?:e|ing)|remov(?:e|ing)|drop(?:ping)?)")
_EN_NOT = (r"(?:do not|don['’]?t|never|must ?n['’]?t|must not|should ?n['’]?t|should not|shall not|may not|can ?not|can['’]t"
           r"|no need to|need ?n['’]?t|not to|without|won['’]t|will not|please not|you not|you please not)")
_EN_DOUBLE = re.compile(rf"\b{_EN_NOT}\b[^,.;!?]{{0,20}}\b(?:not|n['’]t|never)\b[^,.;!?]{{0,12}}\b{_EN_VERB}\b"
                        rf"|\bshouldn['’]?t (?:you|we|i)\b[^,.;!]{{0,20}}\b{_EN_VERB}\b")
# A "not" that asks for the change: "Don't forget to change it", "Can't you make it 30?"
_EN_ASKS = re.compile(rf"\b(?:don['’]?t forget to|do not forget to|why don['’]?t (?:you|we)|why not|(?:can|could|would|won)['’]?t you)(?=\s+(?:please\s+|just\s+)?{_EN_VERB}\b)")
_EN_FORBID = re.compile(rf"\b{_EN_NOT}\s+(?:(?:you|we|i|please|ever|even|just|yet|actually|want to|need to|have to)\s+)*{_EN_VERB}\b")
_EN_KEEP = re.compile(r"\b(?:keep|leav(?:e|ing)|keeping)\b[^,.;!?]{0,60}\b(?:as (?:it|they|that) (?:is|are|was|were)|as[- ]is|alone|unchanged"
                      r"|untouched|the same|the way (?:it|they) (?:is|are)|where (?:it|they) (?:is|are))\b"
                      r"|\b(?:should|must|has to|have to) (?:stay|remain)\b")
_MAYBE = re.compile(r"지 ?(?:는|를|도|좀)? ?(?:마|말|않|못)|면 ?안|선 ?안|서는 ?안|(?<![가-힣])안 |필요|금지|불가|그대로|내버려|놔|유지"
                    r"|\b(?:not|don['’]?t|never|n['’]t|without|cannot|keep|keeping|leave|leaving|stay|remain|no need|dont)\b|n['’]t\b")
# Where one thing said ends and the next begins. A comma or a point between digits is part of a number.
_CUT = re.compile(r"(?<!\d)[,.]|[,.](?!\d)|[;!?？。\n]+|(?<=말)고(?=\s)|(?<=두)고(?=\s)|(?<=놓)고(?=\s)|(?<=않)고(?=\s)|(?<=유지하)고(?=\s)"
                  r"|(?<=그대로 하)고(?=\s)|(?<=유지하)면서|(?<=두)면서|(?<=두)되|(?:(?<=바꾸)|(?<=빼)|(?<=넣)|(?<=고치)|(?<=올리)|(?<=내리)|(?<=늘리)|(?<=줄이)|(?<=제외하)|(?<=변경하)|(?<=수정하)|(?<=추가하)|(?<=취소하)|(?<=으로 하))고(?=\s)|(?<=유지하)되"
                  r"|(?<=[가-힣])(?:지만|는데|은데)(?=\s)|\bbut\b|\bhowever\b|\band\b|\binstead\b|그리고|하지만|대신(?=\s)")
_QUESTION = re.compile(r"[?？]\s*$|얼마|어떻게|\bwhat\b|\bhow\b|\bwhy\b|왜")
_ACTS = re.compile(r"\d|바꿔|바꾸|빼|제외|넣어|넣고|추가|취소|변경|수정|고쳐|올려|내려|늘려|줄여|낮춰|높여|해 ?줘|해 ?주세요|(?:알려|보여|계산해|만들어|짜) ?(?:줘|주)"
                   r"|절반|두 ?배|\b(?:change|set|raise|lower|increase|decrease|reduce|cut|make|update|show|tell|double|halve|plan|create|add|exclude|remove|drop|cancel)\b")


def _forbids(clause: str) -> bool:
    return bool(_KO_FORBID.search(clause) or _KO_KEEP.search(clause) or _EN_FORBID.search(clause) or _EN_KEEP.search(clause))


def _clauses(t: str) -> List[tuple]:
    """(start, end) of every clause, the word or mark that closes one left with it."""
    out, last = [], 0
    for m in _CUT.finditer(t):
        end = m.start() if m.group() in ("but", "however", "and", "instead", "그리고", "하지만") else m.end()
        out.append((last, end))
        last = m.end()
    return [(a, b) for a, b in [*out, (last, len(t))] if t[a:b].strip(" ,.;!?？。\n")]


def _turned_down(text: str, names: Iterable[str]) -> str:
    """`text` without the names it turns down for another one: "수량 말고 단가를 2만원으로", "the price, not the quantity,"."""
    known = sorted({n.lower() for n in names if len(n) > 1}, key=len, reverse=True)
    if not known:
        return text
    said = "(?:" + "|".join(map(re.escape, known)) + ")"
    out = re.sub(rf"(?<![가-힣]){said}(?:은|는|을|를|이|가)? ?(?:말고|이 ?아니라|가 ?아니라|아니라|아니고)\s*,?", " ", text, flags=re.IGNORECASE)
    return re.sub(rf"\s*,?\s*(?<!why )\b(?:not|instead of|rather than)\s+(?:(?:the|its|my|our)\s+)?{said}(?![a-z])(?!\s*(?:to|at|is)\b)\s*,?(?:\s*but\b)?",
                  " ", out, flags=re.IGNORECASE)


def read(text: str, names: Iterable[str] = ()) -> Read:
    """What `text` forbids. `names` are the names of values a message can be about."""
    t = text.lower()
    if re.search(r"말고|아니라|아니고|\bnot\b|instead of|rather than", t):
        left = _turned_down(text, names)
        if left != text:
            inner = read(left)
            return inner if inner.kind else Read(EDIT, " ".join(left.split()), [])
    t = _EN_ASKS.sub(lambda m: " " * len(m.group()), t)
    if not _MAYBE.search(t):
        return Read(NONE, text, [])
    if _KO_DOUBLE.search(t) or _EN_DOUBLE.search(t):
        return Read(UNSURE, text, [])
    spans = _clauses(t)
    held = [_forbids(t[a:b]) for a, b in spans]
    if not any(held):
        return Read(NONE, text, [])
    kept = [text[a:b].strip(" ,.;!?\n") for (a, b), no in zip(spans, held) if no]
    # "30으로 바꾸지 마, 그대로 30이야?": a question asks, whatever it leaves alone
    rest = [text[a:b].strip(" \n") for (a, b), no in zip(spans, held) if not no]
    if not any(_ACTS.search(r.lower()) or _QUESTION.search(r.lower()) for r in rest):
        polite = re.search(r"\b(?:could|can|would|will) you (?:please )?not\b", t)
        return Read(KEEP, text, kept) if polite or not (_QUESTION.search(t) and "?" in t) else Read(NONE, text, [])
    left = " ".join(r for r in rest if r.strip(" ,.;"))
    return Read(EDIT, left.strip(" ,"), kept)
