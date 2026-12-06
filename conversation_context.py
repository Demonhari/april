"""Resolve short follow-ups for local relevance without inventing user facts.

Only completed user messages from the caller's already scoped conversation may
be supplied. This query is used for retrieval and task routing, never saved as
the user's message and never used to grant a capability.
"""
import re

_FOLLOWUP = re.compile(
    r"\b(it|that(?:'s|s)?|those|these|this|them|same|continue|again|more|above|earlier|previous|instead|shorter|longer)\b"
    r"|^(?:and\b|also\b|what about\b|how about\b|yes\b|no\b|okay\b|ok\b|go ahead\b)"
    r"|^(?:now\s+)?(?:proceed|carry on|continue)[.! ]*$"
    r"|(?:ഇത്|അത്|തുടരുക|ഇനി|அதை|இதை|தொடர|इसे|उसे|आगे|जारी)", re.I)
_RESET = re.compile(r"\b(new topic|new question|forget (?:that|this|the previous)|switch topics|unrelated question)\b"
                    r"|പുതിയ വിഷയം|പുതിയ ചോദ്യം|புதிய தலைப்பு|புதிய கேள்வி|नया विषय|नया सवाल", re.I)


def is_contextual_followup(query):
    return (isinstance(query, str) and 0 < len(query.strip()) <= 500
            and len(query.split()) <= 55 and not _RESET.search(query) and bool(_FOLLOWUP.search(query)))


def retrieval_query(query, messages, *, max_chars=6000):
    if not isinstance(query, str):
        raise ValueError("Retrieval needs the user's text.")
    if type(max_chars) is not int or not 500 <= max_chars <= 12000:
        raise ValueError("Use a bounded retrieval query budget.")
    result = {"query": query[:max_chars], "used_history": False, "source_message_ids": [],
              "history_rows_examined": 0, "history_limit": 80, "history_truncated": False,
              "scope": "current conversation; completed user messages only"}
    if not is_contextual_followup(query):
        return result
    previous = []
    messages = list(messages)
    recent = messages[-80:]
    result.update(history_rows_examined=len(recent), history_truncated=len(messages) > len(recent))
    for row in recent:
        if not isinstance(row, dict) or row.get("role") != "user" or row.get("status") != "complete":
            continue
        text = row.get("body", row.get("content", ""))
        if not isinstance(text, str) or not text.strip() or text.strip() == query.strip():
            continue
        previous.append((text.strip(), row.get("id")))
    tail = []
    anchor = None
    for text, ident in reversed(previous):
        if not is_contextual_followup(text):
            anchor = (text, ident)
            break
        if len(tail) < 2:
            tail.append((text, ident))
    selected = ([anchor] if anchor else []) + list(reversed(tail))
    if not selected:
        return result
    budget = max_chars - len(query) - 2
    fragments = []
    ids = []
    for text, ident in selected:
        if budget <= 0:
            break
        fragment = text[:min(2400, budget)]
        fragments.append(fragment)
        budget -= len(fragment) + 1
        if isinstance(ident, (int, str)) and not isinstance(ident, bool):
            ids.append(ident)
    if fragments:
        result.update(query="\n".join([*fragments, query])[-max_chars:], used_history=True, source_message_ids=ids)
    return result
