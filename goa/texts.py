"""A request for a text: translate, sum up or proofread what follows, write a mail, a post, a poem.

What such a message mentions is material, not work: "번역해줘: 내일 회의는 3시입니다" asks for no meeting. `asked` says whether a
message is one, the same with and without a model. A model gets it as it was sent. Without one GOA says so in a line, and
stores nothing. A message made of finished work ("이 견적 메일 문구 써줘") is GOA's own (goa.finished, goa.handover)."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Sequence

from . import i18n, log, notes
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("texts")
finished = later("finished")
frames, spoken, todo = later("frames"), later("spoken"), later("todo")

HEAD, TAIL = 300, 120   # characters: what is asked stands before or after the text it is about
_GIVE = r"(?:\s?(?:좀|한번|하나))?\s?(?:줘|주세요|줄래|주실래|주라|봐|주시|부탁|드려|달라)"
# what is done to a text that is there
_TURN = lazy(rf"(?:번역|통역|요약|교정|교열|첨삭|윤문|퇴고|의역|직역)(?:을|를)?\s?(?:좀\s?)?(?:해|부탁|하(?:면|고|라))|맞춤법|띄어쓰기|오타|비문|(?:자연스럽|매끄럽|부드럽|정중하|공손하|간결하|짧|쉽)게\s?(?:좀\s?)?(?:고쳐|바꿔|다듬|써|풀어){_GIVE}|(?:문장|글|문단|표현)(?:을|를)?\s?(?:좀\s?)?(?:고쳐|다듬|바꿔){_GIVE}"
             rf"|\b(?:translate|summari[sz]e|sum up|proof-?read|paraphrase|rephrase|rewrite|reword|spell-?check|polish|shorten|edit)[\s:](?!the (?:quote|invoice|payslip|list|result)s?\W*$)|\b(?:check|fix) (?:the |my )?(?:grammar|spelling|typos)\b", re.IGNORECASE)
_BODY = lazy(r"[:：]\s*\S.{3}|['\"‘“「『][^'\"’”」』]{4,}['\"’”」』]|(?:이|다음|아래|위|그)\s?(?:글|문장|문단|내용|기사|메일|텍스트|표현)|\b(?:this|the following|these) (?:text|sentence|paragraph|article|e-?mail|passage)?", re.IGNORECASE | re.DOTALL)
_SAY = lazy(r"(?:영어|영문|일본어|중국어|한국어|한글|독일어|프랑스어|스페인어|베트남어)로(?:는)?\s?(?:뭐라고|뭐야|뭐예요|어떻게\s?(?:말|써|쓰|표현|해|하)|뭔지)|(?:영어|영문|일본어|중국어|한국어|독일어|프랑스어|스페인어|베트남어)로\s?(?:번역|옮겨)|\bhow (?:do|would|can) (?:you|i|we) say\b.{1,200}\bin [a-z]+", re.IGNORECASE | re.DOTALL)
# a text that is not there yet
_NOUN = (r"(?:이?메일|편지|손편지|답장|회신|문자|안내문|공지(?:문|글)?|공고(?:문)?|사유서|제안서|보고서|소개서|소개글|기획서|신청서|블로그(?:\s?(?:글|포스트))?|안내글|(?<![가-힣])(?:글|시|기사|동화|자료|카피)|에세이|독후감|감상문|소설|시나리오|노래\s?가사|가사|대본|연설문|축사|발표문|문구|문장|슬로건"
         r"|제목|초안|보도자료|후기|리뷰|캡션|인사말|축하\s?말|일기|반성문|계약서\s?초안|스크립트)")
_WRITE = lazy(rf"{_NOUN}(?:을|를|도|은|는)?\s?(?:[가-힣]{{1,6}}\s){{0,2}}(?:써|적어|작성\s?해|만들어|추천\s?해|지어|뽑아|다듬어|생각해|제안해|준비해|고쳐){_GIVE}"
              + r"|\b(?:write|draft|compose|come up with|help me write)\b(?:\s+(?:me|us|up))?\s+(?:an?|the|some|my|our|two|three|\d+)?\s*(?:[\w'-]+\s+){0,4}?"
              r"(?:e-?mails?|letters?|messages?|haikus?|poems?|essays?|posts?|articles?|story|stories|blogs?|reports?|speech(?:es)?|captions?|announcements?|memos?|scripts?|slogans?|titles?|headlines?|subject lines?|press releases?|bios?|songs?|lyrics|paragraphs?|tweets?|reviews?|copy|notices?|invitations?|toasts?|jokes?|reply|replies)\b", re.IGNORECASE)
_NOT = lazy(r"(?:번역|요약|교정)\s?(?:비|료|단가|견적|비용|건)|(?:쓰|작성하|만드)는\s?(?:법|방법)|어떻게\s?(?:쓰|작성|만들)|\bhow (?:do|to|can|should) (?:i|we)? ?(?:write|draft)\b", re.IGNORECASE)


# one of these is in every such request: a message without any costs no pattern
_CUES = ("써", "적어", "작성", "만들", "추천", "지어", "뽑아", "다듬", "생각해", "제안", "준비", "고쳐", "바꿔", "풀어", "번역", "통역", "요약", "교정", "교열", "첨삭", "윤문", "퇴고", "의역", "직역", "맞춤법", "띄어쓰기", "오타", "비문",
         "로 ", "로는", "write", "draft", "compose", "come up", "translat", "summar", "sum up", "proof", "phrase", "reword", "spell", "polish", "shorten", "edit", "grammar", "typo", "how do", "how would", "how can")


def _around(text: str) -> str:
    return text if len(text) <= HEAD + TAIL else text[:HEAD] + " \n " + text[-TAIL:]


def reads(text: str, skills: Sequence[Any] = ()) -> bool:
    """Whether `text` asks for a text to be written or worked over. `skills`: work whose own name is a text's ("월 경비 보고서")."""
    t = _around(text)
    low = t.lower()
    if not any(w in low for w in _CUES) or _NOT.search(t):
        return False
    if _SAY.search(t) or _TURN.search(t) and _BODY.search(t):
        return True
    m = _WRITE.search(t)
    if m is None:
        return False
    noun = re.search(_NOUN, m.group())
    return not (noun and any(len(w) > 2 and noun.group()[:2] in w and re.search(rf"{re.escape(w)}(?:서|표)?(?:를|을)?\s?(?:좀\s?)?(?:작성|만들|써)", low) for s in skills for w in getattr(s, "triggers", ())))


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """The answer to a request for a text; None when it is none, or when it is made of work that is done."""
    if a.pending or not reads(text, a.skills) or todo.lists(text) or a.n and (spoken.reads(a, text) or frames.reads(a, text)) or not re.search(r"\d", text) and a._jobs() and finished._WRITE.search(text.lower()) and finished._held(a, text, True):
        return None
    if not a.llm.offline:
        _log.info("a text is asked for: the model gets the message as it is")
        a._now.whole = True
        try:
            return a._on("model", text)
        finally:
            a._now.whole = False
    a.n += 1
    ko = i18n.template_lang(a.lang) == "ko"
    return notes.tell(a, text, a.n, "text", "글을 쓰거나 다듬을 모델이 연결되어 있지 않습니다. ‘goa login claude’로 연결한 뒤 다시 보내 주세요. 글에 나온 내용은 저장하거나 계산하지 않았습니다." if ko else
                      "No model is connected to write or edit text. Connect one with “goa login claude” and send it again. Nothing in the text was stored or computed.")


__all__ = ["answer", "reads"]
