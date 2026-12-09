"""Exact, bounded query facets for local similarity; never new instructions.

Conversation retrieval puts the latest user request after prior context. A
prefix-only embedding silently loses that request. These samples retain its
tail, the opening goal and available explicit constraints, and report gaps.
All facets must use one installed model space; unsupported languages stay in
lexical recall rather than being compared across unrelated vector spaces.
"""
import re

MAX_FACETS = 4
FACET_CHARS = 1200
_CONSTRAINT = re.compile(r"\b(?:only|must|never|without|avoid|preserve|do not|don't|instead|at most|at least|no more than)\b|(?:മാത്രം|வேண்டும்|மட்டும்|केवल|सिर्फ)", re.I)


def query_facets(query):
    """Return at most four exact slices, with the latest nonempty line first."""
    if not isinstance(query, str) or not query.strip():
        return [], {"facets": [], "source_chars": len(query) if isinstance(query, str) else 0,
                    "covered_chars": 0, "sampled": False, "usable_facets": 0}
    if len(query) <= FACET_CHARS:
        spans = [(0, len(query))]
    else:
        end = len(query.rstrip())
        last_line = query.rfind("\n", 0, end) + 1
        spans = [(max(last_line, end - FACET_CHARS), end)]

        def add(start, stop):
            start, stop = max(0, start), min(len(query), stop)
            if stop <= start or len(spans) >= MAX_FACETS:
                return
            if any(start >= left and stop <= right for left, right in spans):
                return
            spans.append((start, stop))

        # The opening user goal remains available even for short corrections.
        add(0, FACET_CHARS)
        # Late constraints can sit in a long single line or older steering.
        # Center exact windows on those clauses; do not rewrite their meaning.
        for match in reversed(list(_CONSTRAINT.finditer(query))[-24:]):
            start = max(0, match.start() - 160)
            add(start, min(len(query), start + FACET_CHARS))
            if len(spans) >= MAX_FACETS:
                break
        add(max(0, end - FACET_CHARS), end)
        add(max(0, len(query) // 2 - FACET_CHARS // 2),
            min(len(query), len(query) // 2 + FACET_CHARS // 2))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    covered = sum(end - start for start, end in merged)
    return [query[start:end] for start, end in spans], {
        "facets": [{"start": start, "end": end, "latest": index == 0}
                   for index, (start, end) in enumerate(spans)],
        "source_chars": len(query), "covered_chars": covered,
        "sampled": covered < len(query), "usable_facets": 0}


def model_query(query):
    """Select the current request for language detection, not an old prefix."""
    facets, _ = query_facets(query)
    return facets[0] if facets else ""


def embed_queries(query, embedder, valid):
    """Embed in one model space, preserving exact per-facet availability."""
    facets, coverage = query_facets(query)
    vectors = []
    for sample, source in zip(facets, coverage["facets"]):
        vector = embedder(sample)
        source["usable"] = bool(valid(vector))
        if source["usable"]:
            vectors.append((sample, vector))
    coverage["usable_facets"] = len(vectors)
    coverage["latest_usable"] = bool(coverage["facets"] and coverage["facets"][0]["usable"])
    coverage["cross_language_assumed"] = False
    return vectors, coverage
