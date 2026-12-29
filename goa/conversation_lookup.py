"""Read requests and their recorded replies from the current conversation."""

from .agent import _answer_item, _req_num, _trailers


def _excerpt(text, query):
    folded = text.casefold()
    start = folded.find(query)
    if start < 0:
        return None
    end = start + len(query)
    if len(folded) != len(text):
        # Case folding can expand characters (e.g. ß -> ss). Slice the original text.
        offset = 0
        for i, char in enumerate(text):
            if offset <= start:
                original_start = i
            offset += len(char.casefold())
            if offset >= end:
                start, end = original_start, i + 1
                break
    left, right = max(0, start - 24), min(len(text), min(end, start + 96) + 40)
    return ("…" if left else "") + text[left:right] + ("…" if right < len(text) else "")


def lookup(agent, cmd):
    """Return a page below the given request number, or the full record for one request."""
    kind = cmd["type"]
    before, limit, n = cmd.get("before"), cmd.get("limit", 50), cmd.get("n")
    query = cmd.get("query")
    if kind == "request_detail":
        if type(n) is not int or n < 1:
            return {"error": "request"}
    elif (type(limit) is not int or not 1 <= limit <= 100
          or before is not None and (type(before) is not int or before < 1)):
        return {"error": "page"}
    if kind == "search" and (not isinstance(query, str) or not query.strip()):
        return {"error": "query"}

    # Pin refs for legacy lookups, but don't fill the object cache with a one-off scan.
    with agent.lock, agent.repo.reading(cache_objects=False):
        requests = _index(agent)
        if kind == "request_detail":
            if n not in requests:
                return {"error": "missing"}
            commits = requests[n]
            answers = [_answer_item(sha, _trailers(agent.repo.message(sha)), _body(agent, sha, "answer"))
                       for sha, rid, _ in commits if rid == f"req.{n}"]
            return {"n": n, "text": _original(agent, commits), "answers": answers}

        query = query.strip().casefold() if kind == "search" else None
        rows = []
        for n in sorted(requests, reverse=True):
            if before is not None and n >= before:
                continue
            commits = requests[n]
            if query:
                question = _excerpt(_original(agent, commits), query)
                answer = _latest_match(agent, commits, n, query)
                if question is None and answer is None:
                    continue
            if len(rows) == limit:
                return {"rows": rows, "next_before": rows[-1]["n"]}
            if not query:
                preview = " ".join(_original(agent, commits).split())
                question = preview[:120] + ("…" if len(preview) > 120 else "")
                answer = None
            rows.append({"n": n, "question": question, "answer": answer})
        return {"rows": rows, "next_before": None}


def _index(agent):
    """Only keep commit references, oldest first, for the current answers head."""
    head = agent.repo.rev("answers")
    previous, requests = agent._lookup_index
    if previous != head:
        requests = {}
        for sha, body in reversed(agent.repo.log(head, n=1 << 30) if head else []):
            tr = _trailers(body)
            if tr.get("Answer") not in ("interim", "final"):
                continue
            ids = [r.strip() for r in tr.get("Request", "").split(",") if r.strip()]
            for rid in dict.fromkeys(ids):
                n = _req_num(rid)
                if n:
                    requests.setdefault(n, []).append((sha, rid, len(ids) == 1))
        agent._lookup_index = head, requests
    return requests


def _body(agent, sha, name):
    spec = f"{sha}:{name}.txt"
    return (agent.repo.read_blobs([spec])[spec] or "").removesuffix("\n")


def _original(agent, commits):
    # A later single-request answer can supply a missing or ambiguous original.
    for sha, _, single in commits:
        if single:
            text = _body(agent, sha, "user")
            if text:
                return text
    sha, rid, _ = commits[0]
    source = _trailers(agent.repo.message(sha)).get("Source", "")
    return agent._legacy_request_text(rid, source, {})


def _latest_match(agent, commits, n, query):
    for sha, rid, _ in reversed(commits):
        if rid == f"req.{n}":
            excerpt = _excerpt(_body(agent, sha, "answer"), query)
            if excerpt is not None:
                return excerpt
    return None
