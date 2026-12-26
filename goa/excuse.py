"""Why work with a model failed, in one short sentence of the user's language.

`why` is the one place an error becomes words the user reads: the terminal, `goa serve`, and the MCP tools all use it. The
error itself goes to the log. No text of a program error, no error body, and no key is ever part of the sentence."""
from __future__ import annotations

import errno
import re
import subprocess
from typing import Any

from . import http, i18n
from .replies import BadReply

_SIGN_INS = ("claude-code", "codex")
# What one of our own modules, or a sign-in program, says on purpose. Anything else a program raises is its own trouble.
_OURS = (RuntimeError, ValueError)
_CODE_WORDS = ("object has no", "traceback", "nonetype", "unexpected keyword", "list index", "not subscriptable", "unhashable", "codec can")


def _where_key(llm: Any, ko: bool) -> str:
    name = str(getattr(llm, "name", "") or "")
    if name in _SIGN_INS:
        name = name.partition("-")[0] if name == "claude-code" else name
        return f"‘goa login {name}’으로 다시 로그인해 주세요" if ko else f"Sign in again with “goa login {name}”"
    env = str(getattr(llm, "key_env", "") or "")
    if env:
        return f"환경 변수 {env}의 API 키를 확인해 주세요" if ko else f"Check the API key in {env}"
    return "API 키를 확인해 주세요" if ko else "Check the API key"


_UNWRITABLE = {errno.EACCES, errno.EPERM, errno.EROFS}


def unwritable(exc: BaseException, folder: str = "") -> str:
    """The file or folder `exc` could not write, or "" when it is about something else."""
    if isinstance(exc, OSError) and exc.errno in _UNWRITABLE | {errno.ENOSPC}:
        return str(exc.filename or folder or "?")
    said = str(exc).lower() if isinstance(exc, RuntimeError) else ""
    return folder or "?" if "permission denied" in said or "insufficient permission" in said or "read-only file system" in said else ""


def why(exc: BaseException, llm: Any = None, lang: str = "en") -> str:
    """The reason `exc` stopped the work, without a full stop at its end."""
    ko = i18n.template_lang(lang) == "ko"
    status = getattr(exc, "status", 0)
    if isinstance(exc, http.HTTPError):
        if status in (401, 403):
            return ("모델 서버가 API 키를 받아들이지 않았습니다. " if ko else "The model server did not accept the API key. ") + _where_key(llm, ko)
        if status == 429:
            return "모델 사용 한도에 걸렸습니다. 잠시 뒤에 다시 보내 주세요" if ko else "The model's usage limit was reached. Try again in a while"
        if status >= 500:
            return f"모델 서버에 문제가 있어 답을 받지 못했습니다({status})" if ko else f"The model server is having trouble and gave no answer ({status})"
        return f"모델 서버가 요청을 거절했습니다({status})" if ko else f"The model server refused the request ({status})"
    if isinstance(exc, BadReply):
        return "모델에 여러 번 다시 물었지만 답의 형식이 맞지 않아 읽지 못했습니다" if ko else "I asked the model several times and could not read any of its replies"
    place = unwritable(exc)
    if place and isinstance(exc, OSError):
        full = exc.errno == errno.ENOSPC
        return f"{place}에 쓸 수 없습니다. {'디스크 공간이 없습니다' if full else '폴더의 쓰기 권한을 확인해 주세요'}" if ko else \
            f"I can't write to {place}. {'The disk is full' if full else 'Check that you may write to that folder'}"
    if place:
        return "대화 폴더에 쓸 수 없습니다. 쓰기 권한을 확인해 주세요" if ko else "I can't write to the conversation folder. Check that you may write to it"
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or "timed out" in str(exc):
        return "모델 서버의 응답이 너무 늦어 멈췄습니다" if ko else "The model server took too long to answer"
    if http.dropped(exc):
        return "모델 서버에 연결하지 못했습니다" if ko else "I couldn't reach the model server"
    said = http.masked(re.sub(r"\s*\n\s*", " ", str(exc).strip())).rstrip(".")
    if type(exc) in _OURS and said and not said.startswith(("{", "[")) and not any(w in said.lower() for w in _CODE_WORDS):
        return said
    return "예상하지 못한 문제로 멈췄습니다. 자세한 내용은 GOA_LOG=info로 볼 수 있습니다" if ko else "Something unexpected went wrong. Run it with GOA_LOG=info to see the details"


__all__ = ["unwritable", "why"]
