"""Explicit request and item selection for corrections."""
import re


def target_id(text, candidates, reply=False):
    value = text.strip().casefold()
    identifier = r"(?<![\w/])(?:req[./]|r)([1-9][0-9]*)(?![a-z0-9_])"
    ids = set(re.findall(identifier, value))
    names = set()
    named_by_alias = {}
    for number, labels in candidates.items():
        aliases = {label.casefold() for label in labels}
        title = labels[0].casefold()
        for suffix in (" 출장 일정", " trip plan"):
            if title.endswith(suffix):
                aliases.add(title[:-len(suffix)])
        for alias in aliases:
            pattern = r"(?<!\w)" + re.escape(alias) + r"(?:이야|야|에서만|으로|은|는)?(?!\w)"
            if (re.fullmatch(pattern, value) if reply else re.search(pattern, value)):
                names.add(number)
                named_by_alias.setdefault(alias, set()).add(number)
    if reply and ids and not re.fullmatch(identifier, value):
        return None
    matches = ids if ids else names
    if len(matches) == 1:
        number = next(iter(matches))
        if number in candidates and all(number in group for group in named_by_alias.values()):
            return number
    return None


def csv_email_scopes(text, state, lang):
    """Ask for the column owner when both CSV exports carry the requested email field."""
    if not re.search(r"(?:이메일|email)", text, re.I) or not re.search(r"빼|제외|remove|exclude", text, re.I):
        return []
    if re.search(r"일반|관리자|regular|admin", text, re.I):
        return []
    if all(state.get(cid) for cid in ("csv.regular.email", "csv.admin.email")):
        return ["일반 CSV", "관리자 CSV"] if lang == "ko" else ["regular CSV", "admin CSV"]
    return []
