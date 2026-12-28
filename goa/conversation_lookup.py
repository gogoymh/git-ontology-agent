"""Read requests and their recorded replies from the current conversation."""
from bisect import bisect_left, bisect_right
from itertools import accumulate


def _excerpt(text, query):
    folded = text.casefold()
    start = folded.find(query)
    if start < 0:
        return None
    end = start + len(query)
    if len(folded) != len(text):
        # Case folding can expand characters (e.g. ß -> ss). Slice the original text.
        offsets = list(accumulate((len(c.casefold()) for c in text), initial=0))
        start = bisect_right(offsets, start) - 1
        end = bisect_left(offsets, end)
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

    # One history read gives a consistent view of the answer branch while work continues.
    items = agent.history(limit=1 << 30, lookup=True)
    requests = {i["n"]: i["text"] for i in items if i["type"] == "user"}
    if kind == "request_detail":
        if n not in requests:
            return {"error": "missing"}
        rid = f"req.{n}"
        answers = [i for i in items if i["type"] == "answer"
                   and rid in {r.strip() for r in i["request"].split(",")}]
        return {"n": n, "text": requests[n], "answers": answers}

    answer_matches = {}
    if kind == "search":
        query = query.strip().casefold()
        for item in reversed(items):
            if item["type"] != "answer":
                continue
            excerpt = _excerpt(item["text"], query)
            if excerpt is not None:
                for rid in item["request"].split(","):
                    answer_matches.setdefault(rid.strip(), excerpt)

    rows = []
    for n in sorted(requests, reverse=True):
        if before is not None and n >= before:
            continue
        text = requests[n]
        if kind == "search":
            question = _excerpt(text, query)
            answer = answer_matches.get(f"req.{n}")
            if question is None and answer is None:
                continue
            row = {"n": n, "question": question, "answer": answer}
        else:
            preview = " ".join(text.split())
            row = {"n": n, "question": preview[:120] + ("…" if len(preview) > 120 else ""), "answer": None}
        rows.append(row)
        if len(rows) > limit:
            return {"rows": rows[:-1], "next_before": rows[-2]["n"]}
    return {"rows": rows, "next_before": None}
