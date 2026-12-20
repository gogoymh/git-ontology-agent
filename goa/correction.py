"""Explicit request and item selection for corrections."""
import re
from typing import Dict, List, Optional, Sequence, Tuple

from . import i18n

REQUEST_ID = r"(?<![\w/])(?:req[./]|r)([1-9][0-9]*)(?![a-z0-9_])"

_ATTR_ALIASES: Dict[str, Tuple[str, ...]] = {
    "email": ("email", "e-mail", "이메일", "메일"),
    "phone": ("phone", "전화번호", "전화", "연락처"),
    "name": ("name", "이름", "명칭"),
    "timeout": ("timeout", "타임아웃", "제한시간", "제한 시간", "대기시간", "대기 시간"),
    "limit": ("limit", "한도", "제한", "상한"),
    "quota": ("quota", "쿼터", "할당량"),
    "budget": ("budget", "예산", "경비", "비용"),
    "port": ("port", "포트"),
    "host": ("host", "호스트"),
    "url": ("url", "주소", "엔드포인트", "endpoint"),
    "endpoint": ("endpoint", "엔드포인트", "주소", "url"),
    "role": ("role", "역할", "권한"),
    "token": ("token", "토큰"),
    "key": ("key", "키"),
    "auth": ("auth", "인증"),
    "format": ("format", "포맷", "형식"),
    "sort": ("sort", "정렬"),
    "order": ("order", "순서", "정렬"),
    "price": ("price", "가격", "요금"),
    "cost": ("cost", "비용"),
    "fee": ("fee", "수수료", "요금"),
    "status": ("status", "상태"),
    "enabled": ("enabled", "활성화", "활성", "사용"),
    "header": ("header", "headers", "헤더"),
    "headers": ("headers", "header", "헤더"),
    "column": ("column", "columns", "컬럼", "열"),
    "columns": ("columns", "column", "컬럼", "열"),
    "field": ("field", "fields", "필드", "항목"),
    "fields": ("fields", "field", "필드", "항목"),
    "cache": ("cache", "캐시"),
    "ttl": ("ttl", "만료", "유효시간", "유효 시간"),
    "retry": ("retry", "retries", "재시도"),
    "retries": ("retries", "retry", "재시도"),
    "interval": ("interval", "주기", "간격"),
    "schedule": ("schedule", "일정", "스케줄", "시각"),
    "level": ("level", "레벨", "수준", "단계"),
    "mode": ("mode", "모드", "방식"),
    "size": ("size", "크기", "용량"),
    "path": ("path", "경로"),
}

_OWNER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "regular": ("regular", "일반", "기본"),
    "admin": ("admin", "administrator", "관리자", "어드민"),
    "public": ("public", "공개", "외부"),
    "internal": ("internal", "내부"),
    "private": ("private", "비공개", "개인"),
    "user": ("user", "users", "사용자", "유저", "회원"),
    "users": ("users", "user", "사용자", "유저", "회원"),
    "guest": ("guest", "게스트", "비회원"),
    "staff": ("staff", "직원", "스태프"),
    "member": ("member", "members", "회원", "멤버"),
    "members": ("members", "member", "회원", "멤버"),
    "client": ("client", "클라이언트", "고객"),
    "server": ("server", "서버"),
    "web": ("web", "웹"),
    "mobile": ("mobile", "모바일", "앱"),
    "dev": ("dev", "development", "개발"),
    "prod": ("prod", "production", "운영", "프로덕션"),
    "staging": ("staging", "스테이징"),
    "sales": ("sales", "영업"),
    "ops": ("ops", "운영"),
}

_OWNER_ALIAS_GROUPS: Dict[str, Tuple[str, ...]] = {}
for _canon, _aliases in _OWNER_ALIASES.items():
    _group = tuple(dict.fromkeys([_canon.casefold(), *(a.casefold() for a in _aliases)]))
    for _term in _group:
        _prev = _OWNER_ALIAS_GROUPS.get(_term, ())
        _OWNER_ALIAS_GROUPS[_term] = tuple(dict.fromkeys([*_prev, *_group]))

_CHANGE_CUE = re.compile(
    r"빼|제외|삭제|없애|지워|바꿔|바꾸|변경|수정|고쳐|고치|줄여|줄이|늘려|늘리|낮춰|낮추|올려|올리"
    r"|설정|지정|맞춰|맞추|제한|추가|포함|넣어|꺼|끄|켜|비활성|활성|대신|말고|아니라|아니고"
    r"|이하|이상|이내|미만|초과|(?:으로|로)(?![가-힣])"
    r"|\b(?:remove|exclude|drop|delete|omit|without|disable|enable|change|set|update|modify|fix"
    r"|make|keep|use|lower|raise|increase|decrease|reduce|cap|limit|add|include|turn|switch|instead|to|under|below|within)\b",
    re.I,
)


def target_id(text, candidates, reply=False):
    value = text.strip().casefold()
    ids = set(re.findall(REQUEST_ID, value))
    names = set()
    named_by_alias = {}
    for number, labels in candidates.items():
        aliases = {label.casefold() for label in labels if label}
        title = labels[0].casefold() if labels and labels[0] else ""
        for suffix in (" 출장 일정", " trip plan", " 작성해줘", " 작성", " 구현해줘", " 구현", " 짜줘", " 해줘"):
            if title.endswith(suffix) and title[:-len(suffix)].strip():
                aliases.add(title[:-len(suffix)].strip())
        for alias in aliases:
            if not alias:
                continue
            pattern = r"(?<!\w)" + re.escape(alias) + r"(?:이야|야|에서만|에서|의|으로|은|는|쪽|건)?(?!\w)"
            if (re.fullmatch(pattern, value) if reply else re.search(pattern, value)):
                names.add(number)
                named_by_alias.setdefault(alias, set()).add(number)
    if reply and ids and not re.fullmatch(REQUEST_ID, value):
        return None
    matches = ids if ids else names
    if len(matches) == 1:
        number = next(iter(matches))
        if number in candidates and all(number in group for group in named_by_alias.values()):
            return number
    return None


def _term_in_text(term: str, text_low: str) -> bool:
    t = term.strip().casefold()
    if not t:
        return False
    if t.isascii():
        return bool(re.search(r"(?<![a-z0-9_])" + re.escape(t) + r"(?![a-z0-9_])", text_low))
    if len(t) == 1:
        return bool(re.search(r"(?<![가-힣])" + re.escape(t)
                              + r"(?:은|는|이|가|을|를|도|만|에서|으로|로)?(?![가-힣])", text_low))
    return t in text_low


def _scope_labels_for_group(prefix: str, attr: str, bucket: List[Tuple[str, object]], state, ko: bool,
                            attr_terms: Optional[set] = None) -> List[str]:
    owners = [o for o, _ in bucket]
    if (prefix, attr) == ("csv", "email") and {"regular", "admin"} <= set(owners):
        ordered = ["regular", "admin", *(o for o in owners if o not in ("regular", "admin"))]
        out: List[str] = []
        for o in ordered:
            if o == "regular":
                out.append("일반 CSV" if ko else "regular CSV")
            elif o == "admin":
                out.append("관리자 CSV" if ko else "admin CSV")
            else:
                out.append(f"{o} CSV")
        return out

    claim_labels = [(getattr(c, "label", "") or "").strip() for _, c in bucket]
    if all(claim_labels):
        split_words = [lbl.split() for lbl in claim_labels]
        common_suffix = 0
        min_len = min(len(ws) for ws in split_words)
        p_low = prefix.casefold()
        a_set = attr_terms or set()
        while common_suffix < min_len - 1:
            tok = split_words[0][-1 - common_suffix].casefold()
            if tok == p_low or (common_suffix > 0 and tok not in a_set):
                break
            if all(ws[-1 - common_suffix].casefold() == tok for ws in split_words):
                common_suffix += 1
            else:
                break
        trimmed = [" ".join(ws[:len(ws) - common_suffix]) if common_suffix else " ".join(ws) for ws in split_words]
        if all(trimmed) and len(set(t.casefold() for t in trimmed)) == len(bucket):
            return trimmed

    parent_labels = []
    for o, _ in bucket:
        parent = state.get(f"{prefix}.{o}")
        lbl = (getattr(parent, "label", "") or "").strip() if parent is not None else ""
        parent_labels.append(lbl)
    if all(parent_labels) and len(set(lbl.casefold() for lbl in parent_labels)) == len(bucket):
        return parent_labels

    p_disp = prefix.upper() if (len(prefix) <= 3 and prefix.isascii()) else prefix
    return [f"{o} {p_disp}" for o in owners]


def owner_scopes(text: str, state, lang: str) -> List[str]:
    """Return candidate owner scope labels when `state` has 2+ `<prefix>.<owner>.<attr>` owners
    for the attribute `text` modifies without naming an owner."""
    raw = (text or "").strip()
    if not raw or not _CHANGE_CUE.search(raw):
        return []
    text_low = raw.casefold()
    ko = i18n.template_lang(lang) == "ko"

    groups: Dict[Tuple[str, str], List[Tuple[str, object]]] = {}
    for c in state:
        if c.type in ("Request", "Progress") or c.status == "superseded" or "#" in c.id:
            continue
        parts = c.id.split(".")
        if len(parts) < 3:
            continue
        prefix, owner, attr = parts[0], parts[1], ".".join(parts[2:])
        bucket = groups.setdefault((prefix, attr), [])
        if all(existing_owner != owner for existing_owner, _ in bucket):
            bucket.append((owner, c))

    for (prefix, attr), bucket in groups.items():
        if len(bucket) < 2:
            continue
        attr_key = attr.casefold()
        attr_terms = {attr_key, attr_key.replace("_", " "), attr_key.replace(".", " ")}
        for sub in re.split(r"[._]", attr_key):
            if sub:
                attr_terms.add(sub)
                attr_terms.update(_ATTR_ALIASES.get(sub, ()))
        attr_terms.update(_ATTR_ALIASES.get(attr_key, ()))

        claim_labels = [(getattr(c, "label", "") or "").strip() for _, c in bucket]
        if all(claim_labels):
            token_sets = [{w.casefold() for w in lbl.split() if len(w) >= 2} for lbl in claim_labels]
            common_tokens = set.intersection(*token_sets) if token_sets else set()
            common_tokens.discard(prefix.casefold())
            attr_terms.update(common_tokens)

        if not any(_term_in_text(term, text_low) for term in attr_terms):
            continue

        if (prefix, attr) == ("csv", "email") and {"regular", "admin"} <= {o for o, _ in bucket}:
            bucket = sorted(bucket, key=lambda item: (0 if item[0] == "regular" else 1 if item[0] == "admin" else 2))

        scopes = _scope_labels_for_group(prefix, attr, bucket, state, ko, attr_terms)
        scope_token_sets = [{w.casefold() for w in sc.split() if w} for sc in scopes]
        shared_scope_tokens = set.intersection(*scope_token_sets) if scope_token_sets else set()

        owner_named = False
        for (owner, claim), sc, sc_tokens in zip(bucket, scopes, scope_token_sets):
            o_key = owner.casefold()
            o_terms = {o_key, o_key.replace("_", " "), sc.casefold()}
            o_terms.update(_OWNER_ALIASES.get(o_key, ()))
            o_terms.update(sc_tokens - shared_scope_tokens)
            c_lbl = (getattr(claim, "label", "") or "").strip().casefold()
            if c_lbl:
                for tok in c_lbl.split():
                    if tok not in shared_scope_tokens and tok not in attr_terms and tok != prefix.casefold():
                        o_terms.add(tok)
            if any(_term_in_text(term, text_low) for term in o_terms):
                owner_named = True
                break
        if not owner_named:
            return scopes
    return []


def csv_email_scopes(text, state, lang):
    """Ask for the attribute owner when 2+ owners carry `<prefix>.<owner>.<attr>` (including CSV email)."""
    return owner_scopes(text, state, lang)


def match_scope_reply(reply: str, scopes: Sequence[str]) -> Optional[str]:
    """Match a user's clarification reply against candidate `scopes`, returning the unique scope label or None."""
    val = (reply or "").strip().casefold()
    if not val or not scopes:
        return None
    if re.search(r"[,;\n]|\b(?:and|also)\b|그리고|또\s", val):
        return None
    for label in scopes:
        low = label.casefold()
        ko_pat = re.escape(low) + r"(?:에서만|에서|만|으로|로|에|이야|야|이요|요)?"
        en_pat = r"(?:(?:only|in|for|from|on)\s+)?" + re.escape(low) + r"(?:\s+only)?"
        if re.fullmatch(ko_pat, val) or re.fullmatch(en_pat, val):
            return label

    token_sets = [{w.casefold() for w in sc.split() if w} for sc in scopes]
    shared = set.intersection(*token_sets) if token_sets else set()
    hits: List[str] = []
    for label, toks in zip(scopes, token_sets):
        low_label = label.casefold()
        unique_toks = set(toks - shared)
        candidates = set(unique_toks)
        for tok in list(unique_toks):
            aliases = _OWNER_ALIAS_GROUPS.get(tok, ())
            candidates.update(aliases)
            for alias in aliases:
                if alias and alias != tok:
                    candidates.add(re.sub(r"(?<!\w)" + re.escape(tok) + r"(?!\w)", alias, low_label))
        matched = False
        for tok in candidates:
            if not tok:
                continue
            ko_pat = re.escape(tok) + r"(?:에서만|에서|만|으로|로|에|이야|야|이요|요)?"
            en_pat = r"(?:(?:only|in|for|from|on)\s+)?" + re.escape(tok) + r"(?:\s+only)?"
            if re.fullmatch(ko_pat, val) or re.fullmatch(en_pat, val):
                matched = True
                break
        if matched:
            hits.append(label)
    return hits[0] if len(hits) == 1 else None
