"""The end of a message that only asks to see the result: "철수 빼고 | 다시 계산해줘", "견적서: ... | 정리해서 보여줘", "and redo it".

Every work is computed again and shown after a change anyway, so these words ask for nothing more, and they name nothing: not a
person of a split, an item of a list or a to-do. `cut` takes them off before anything reads the message, and is the only place
that does. The change before them gets the ending of an order of its own ("철수 빼줘"); a question ("의자 빼고 총액 알려줘") stays one."""
from __future__ import annotations

import re

from . import log
from .intake import Message, whole
from .patterns import lazy

_log = log.get("tails")
MAX_CHARS = 2000

_GIVE = r"(?:줘요?|주세요|주라|줄래요?|주실래요?|줄 ?수 ?있어요?|봐|보자|부탁해요?|부탁드려요|부탁드립니다)?"
_AGAIN = r"(?:(?:다시|새로|한 ?번(?: 더)?|좀|이제|그럼|바로|전체|결과(?:를|도)?|목록(?:을|도)?|표(?:로|를)?|깔끔하게)\s+)*"
_SHOW = r"(?:계산|정리|정산|합산|산출|작성|출력|표시|처리)\s?(?:해서?|하고)?|나눠서?|뽑아서?|보여|알려|적어서?|짜서?|만들어서?|내어?|돌려서?|써서?|해"
_TAIL_KO = lazy(rf"^{_AGAIN}(?:(?:{_SHOW})\s*){{1,3}}{_GIVE}[\s.!~?？]*$")
_TOTAL_KO = r"(?:합계|총액|총합|합|총 ?금액|전체 ?금액)(?:를|을|은|는|만|도|이|가)?"
_ASKED_KO = lazy(rf"^{_AGAIN}(?P<what>{_TOTAL_KO})\s*(?:좀 )?(?:알려|보여|계산해|내|뽑아)\s?{_GIVE}[\s.!~?？]*$")
_JOINT = lazy(r"(?P<stem>빼|제외하|삭제하|지우|없애|추가하|넣|더하|포함하|바꾸|변경하|수정하|고치|늘리|줄이|올리|내리|낮추|높이|깎|맞추|적용하)고\s+"
              r"|(?P<so>빼|제외해|삭제해|지워|없애|추가해|넣어|더해|포함해|바꿔|변경해|수정해|고쳐|늘려|줄여|올려|내려|낮춰|높여|깎아|맞춰|적용해)서\s+")
_ORDER = {"빼": "빼줘", "제외하": "제외해줘", "삭제하": "삭제해줘", "지우": "지워줘", "없애": "없애줘", "추가하": "추가해줘", "넣": "넣어줘", "더하": "추가해줘", "포함하": "추가해줘", "바꾸": "바꿔줘", "변경하": "변경해줘", "수정하": "수정해줘", "고치": "고쳐줘",
          "늘리": "늘려줘", "줄이": "줄여줘", "올리": "올려줘", "내리": "내려줘", "낮추": "낮춰줘", "높이": "높여줘", "깎": "깎아줘", "맞추": "맞춰줘", "적용하": "적용해줘"}
_WITHOUT = lazy(rf"^(?P<what>[^\d,.?!]{{1,16}}?)\s?없이\s+(?P<rest>(?:다시|새로)\s+.+)$")
_HEADED = lazy(r"^[^\d:\n]{1,24}[:：]\s")
_AFTER_LIST = lazy(rf"(?:\s?,\s{{0,3}}|(?:(?<=\d)|(?<=\d[원개명일주월년%])|(?<=[천만억]원))\s{{1,3}})(?P<tail>(?:{_TOTAL_KO}\s*)?{_AGAIN}(?:(?:{_SHOW})\s*){{1,3}}(?:줘요?|주세요|주라|줄래요?|부탁해요?))[\s.!~]*$")

_REDO = r"(?:re-?(?:calculate|compute|do|run|work)|(?:do|run|work|calculate|compute|figure) (?:it|that|this|them|the (?:total|quote|numbers|list|schedule))(?: (?:all|out|over))*(?: again)?)(?: (?:it|that|this|them|everything|the (?:total|quote|numbers|list|schedule)))?(?: again| once more)?"
_SEE = r"(?:show|give|send|tell|print)(?: me| us)? (?:it|that|the (?:new |updated |full |whole )?(?:list|result|results|total|totals|quote|schedule|numbers))(?: again)?"
_TAIL_EN = lazy(rf"(?<!\s)(?:\s?,)?\s{{1,3}}(?:and|then|and then)\s+(?:please )?(?:{_REDO}|{_SEE})(?: please)?[\s.!]*$|\s?,\s{{0,3}}(?:please )?(?:{_REDO}|{_SEE})(?: please)?[\s.!]*$", re.IGNORECASE)
_LEAD_EN = lazy(rf"^\W*(?:please |can you |could you )?{_REDO}\s+(?P<how>with|at|for|without)\s+(?P<rest>[^?]{{2,60}}?)(?: please)?[\s.!]*$", re.IGNORECASE)


def cut(text: str) -> str:
    """`text` without the words at its end that only ask for the result."""
    if len(text) > MAX_CHARS or "\n" in text.strip():
        return text
    got = (_korean if re.search("[가-힣]", text) else _english)(str(text).strip())
    if not got or got == str(text).strip():
        return text
    _log.info("read without the request to show the result: %r", got[:120])
    return Message(got, whole(text), getattr(text, "redacted", False))


def _korean(t: str) -> str:
    if _HEADED.match(t):
        m = _AFTER_LIST.search(t)
        return t[:m.start()].rstrip(" ,") if m and len(t[:m.start()].split(":", 1)[-1].strip()) > 1 else ""
    m = _WITHOUT.match(t)
    if m and _TAIL_KO.match(m.group("rest")):
        return f"{m.group('what')} 빼줘"
    joints = list(_JOINT.finditer(t))
    if not joints:
        return ""
    last = joints[-1]
    head, rest = t[:last.start()], t[last.end():]
    if not head.strip():
        return ""
    if _ASKED_KO.match(rest):
        total = re.match(_TOTAL_KO, _ASKED_KO.match(rest).group("what")).group()   # type: ignore[union-attr]
        return f"{t[:last.end()]}{re.sub(r'(?:를|을|은|는|만|도|이|가)$', '', total)} 얼마야?" if last.group().startswith(("빼", "제외")) else ""
    if not _TAIL_KO.match(rest):
        return ""
    order = _ORDER[last.group("stem")] if last.group("stem") else ("추가해" if last.group("so") in ("더해", "포함해") else last.group("so")) + "줘"
    return head + order


def _english(t: str) -> str:
    m = _LEAD_EN.match(t)
    if m:
        rest = re.sub(r"^the\s+", "", m.group("rest"))
        if m.group("how").lower() == "without":
            return f"remove the {rest}"
        return f"change it to {rest}" if re.match(r"[₩$]?\d", rest) else ""
    m = _TAIL_EN.search(t)
    return t[:m.start()].rstrip(" ,") if m and len(t[:m.start()].split()) > 1 else ""


__all__ = ["cut"]
