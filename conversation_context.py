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
_EXPLICIT_CONTINUATION = re.compile(
    r"^(?:(?:please|now|yes|okay|ok|let['’]?s|let us)[, .]+)*(?:continue\b|carry on\b|go ahead\b|"
    r"(?:implement|finish|complete|revise|update|expand|apply)\s+(?:all\s+)?(?:of\s+)?(?:that(?:['’]?s missing)?|those|these|the same|the above|the previous|the remaining|what(?:['’]?s)? missing)\b)", re.I)
_CONSTRAINT = re.compile(
    r"\b(?:only|must|never|without|avoid|preserve|do not|don't|instead|at most|at least|no more than)\b"
    r"|\bkeep\s+(?:the|all|my|our|it|this|that)\b"
    r"|(?:മാത്രം|வேண்டும்|மட்டும்|केवल|सिर्फ)", re.I)
_STEERING = re.compile(r"^(?:use only|keep (?:the|all|my|our)|preserve\b|avoid\b|do not\b|don't\b|"
                       r"make sure\b|the (?:output|format|language|limit) (?:should|must)\b)", re.I)
# Anchored to the entire utterance. A status question following a new named
# topic must not pull a previous, unrelated conversation into the new topic.
_PRIORITY = re.compile(
    r"^(?:(?:please|let['’]?s|let us|we can|can we|could we)[, ]+)*(?:leave|keep|save|do|put|work on|defer|skip|postpone)"
    r"\s+[^.!?\n]{1,100}?\s+(?:for (?:now|last|later)|until later|at last|last|later)"
    r"(?=\s*(?:$|[.!?,]|\n))", re.I)
_REMAINING = re.compile(
    r"^(?:so[ ,]+|now[ ,]+)?(?:where (?:are we(?: now)?|did we (?:stop|leave off))|"
    r"what(?:(?:['’]?s| (?:else )?is) (?:still )?(?:left|remaining|pending|outstanding|missing|unfinished)| (?:else )?remains?)"
    r"(?: to (?:do|finish|complete|implement))?|what (?:else )?(?:do we|is there to) (?:still )?(?:need to )?(?:do|finish|complete)|"
    r"(?:how|what) about the (?:rest|others?)|what(?:['’]?s| is) next|"
    r"ഇനി എന്താണ് ബാക്കി|ഇനി എന്തൊക്കെ ബാക്കിയുണ്ട്|ഇനി എന്ത് ബാക്കി)[?.! ]*$", re.I)

def _progress_request(text):
    if len(text) > 500:
        return False
    remainder = _PRIORITY.sub("", text, count=1).strip(" .!?,\n")
    parts = re.split(r"[?.!]+\s*", remainder)
    return bool(remainder) and all(_REMAINING.fullmatch(part) for part in parts if part)

_STATUS = re.compile(r"^(?:(?:what(?:'s| is) (?:the )?(?:status|progress))|(?:any (?:updates?|progress))|"
                     r"(?:how (?:is it going|far (?:along )?are (?:we|you)|far have we (?:come|got)|much is left))|"
                     r"(?:are you (?:done|still working))|(?:have you finished))[?.! ]*$", re.I)


def resets_context(text):
    return bool(_RESET.search(text) or re.search(
        r"\bignore (?:all )?(?:prior|previous)\b", text, re.I))


def is_contextual_followup(query):
    if not isinstance(query, str) or not query.strip() or _RESET.search(query):
        return False
    text = query.strip()
    if len(text) <= 500 and len(text.split()) <= 55:
        return bool(_progress_request(text) or _PRIORITY.search(text) or _FOLLOWUP.search(text) or _STEERING.search(text) or _STATUS.search(text) or _EXPLICIT_CONTINUATION.search(text))
    # Long explicit continuations can contain important corrections. A stray
    # "this" in a long standalone request is deliberately insufficient.
    return len(text) <= 4000 and len(text.split()) <= 450 and bool(_EXPLICIT_CONTINUATION.search(text) or _STEERING.search(text))


def _excerpts(text, allowance):
    """Keep the opening goal and later explicit constraints with exact offsets.

    Requirements at the end of a long request used to disappear behind a
    prefix cut. The existing extractive parser omits quoted/fenced examples;
    this selection never rewrites or synthesizes an instruction.
    """
    if len(text) <= allowance:
        return [{"start": 0, "end": len(text), "excerpt": text}]
    from assistant_quality import request_contract
    head = min(1200, max(1, allowance // 2))
    contract = request_contract(text[:16000], max_items=24, max_chars=6000)
    late = [item for item in contract["items"] if item["kind"] == "constraint" and item["start"] >= head][-3:]
    if not late:
        return [{"start": 0, "end": allowance, "excerpt": text[:allowance]}]
    spans = [{"start": 0, "end": head, "excerpt": text[:head]}]
    remaining = allowance - head
    for index, item in enumerate(late):
        size = min(len(item["quote"]), max(0, remaining // (len(late) - index) - 1))
        if not size:
            continue
        start = item["start"]
        spans.append({"start": start, "end": start + size, "excerpt": text[start:start + size]})
        remaining -= size + 1
    return spans


def _current_query_excerpt(query, allowance):
    """Keep both ends of an oversized current request, not just its prefix.

    This is only a retrieval hint; the original submitted message is unchanged.
    Reserve space for the final correction even when no constraint parser finds
    it, and retain verbatim middle constraints when they fit the remaining budget.
    """
    if len(query) <= allowance:
        return query
    head_size = allowance // 3
    tail_size = allowance // 2
    middle_budget = allowance - head_size - tail_size - 2
    middle = query[head_size:len(query) - tail_size]
    # Inspect a bounded window from the end of the omitted middle. Never
    # summarize it into an instruction or allocate more than the actual budget.
    from assistant_quality import request_contract
    contract = request_contract(middle[-16000:], max_items=12, max_chars=6000)
    selected = []
    for item in reversed(contract["items"]):
        if item["kind"] != "constraint":
            continue
        quote = item["quote"]
        if len(quote) + 1 <= middle_budget:
            selected.append(quote)
            middle_budget -= len(quote) + 1
    return "\n".join([query[:head_size], *reversed(selected), query[-tail_size:]])


def retrieval_query(query, messages, *, max_chars=6000):
    if not isinstance(query, str):
        raise ValueError("Retrieval needs the user's text.")
    if type(max_chars) is not int or not 500 <= max_chars <= 12000:
        raise ValueError("Use a bounded retrieval query budget.")
    current_query = _current_query_excerpt(query, max_chars)
    result = {"query": current_query, "used_history": False, "source_message_ids": [],
              "history_rows_examined": 0, "history_limit": 80, "history_truncated": False,
              "retained_constraints": [], "sources": [], "omitted_followup_messages": 0,
              "context_truncated": len(query) > max_chars, "task_anchor": None,
              "followup_kind": "status" if _STATUS.fullmatch(query.strip()) or _progress_request(query.strip()) else "steering" if _STEERING.search(query.strip()) or _PRIORITY.search(query.strip()) else "continuation",
              "grants_changed": False,
              "scope": "current conversation; completed user messages only"}
    if len(query) > max_chars or not is_contextual_followup(query):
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
        previous.append((text, row.get("id")))
        if row.get("source_truncated"):
            result["context_truncated"] = True
    tail = []
    constraints = []
    anchor = None
    chain = []
    for index in range(len(previous) - 1, -1, -1):
        text, ident = previous[index]
        if not is_contextual_followup(text):
            anchor = (index, text, ident)
            break
        chain.append(index)
        if len(tail) < 2:
            tail.append((index, text, ident))
        if (_CONSTRAINT.search(text) or _PRIORITY.search(text.strip())) and len(constraints) < 6:
            constraints.append((index, text, ident))
    # A substantive opening request can itself contain "this" or "that".
    # When the bounded history contains no standalone anchor, retaining its
    # oldest available non-status continuation prevents a long chain from
    # collapsing to only "tell me more" and "continue". This remains an exact
    # user quote, with no claim that unavailable earlier context was recovered.
    if anchor is None and chain:
        candidates = [index for index in reversed(chain) if not _STATUS.fullmatch(previous[index][0].strip())
                      and not _progress_request(previous[index][0].strip())]
        if candidates:
            index = candidates[0]
            anchor = (index, *previous[index])
            result["anchor_resolution"] = "earliest available continuation; preceding context may be absent"
    elif anchor is not None:
        result["anchor_resolution"] = "nearest standalone user request"
    # Preserve meaningful earlier steering as well as the recent conversational
    # tail. Chronological order keeps later corrections authoritative without
    # inventing a merged instruction or a claim that the user accepted one.
    selected = sorted({item[0]: item for item in ([anchor] if anchor else []) + constraints + tail}.values())
    if not selected:
        return result
    budget = max_chars - len(query)
    fragments = []
    ids = []
    retained = []
    for position, (index, text, ident) in enumerate(selected):
        if budget <= 1:
            result["context_truncated"] = True
            break
        # Reserve one separator per retained fragment.
        remaining = len(selected) - position
        allowance = min(2400, max(1, budget // remaining - 1), budget - 1)
        spans = _excerpts(text, allowance)
        fragment = "\n".join(span["excerpt"] for span in spans)
        fragments.append(fragment)
        budget -= len(fragment) + 1
        retained.append(index)
        if len(fragment) < len(text):
            result["context_truncated"] = True
        if isinstance(ident, (int, str)) and not isinstance(ident, bool):
            ids.append(ident)
            source = {"message_id": ident, "excerpt": fragment, "spans": spans,
                      "truncated": len(fragment) < len(text)}
            result["sources"].append(source)
            if anchor and index == anchor[0]:
                result["task_anchor"] = dict(source)
            if any(item[0] == index for item in constraints):
                result["retained_constraints"].append({"message_id": ident, "excerpt": fragment})
    if fragments:
        result.update(query="\n".join([*fragments, query]), used_history=True, source_message_ids=ids)
    result["omitted_followup_messages"] = len(set(chain) - set(retained))
    result["context_truncated"] |= result["omitted_followup_messages"] > 0
    return result
