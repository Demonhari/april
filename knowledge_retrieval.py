"""Local ranked passages with source identity, honest coverage and bounded work."""
import math
import re


def _tokens(text):
    from memory_language import terms
    # Combining marks remain attached; shared concepts bridge common Tamil,
    # Tanglish and English queries without translating or changing source text.
    return terms(text)


def _overlaps(left, right):
    if left["file_id"] != right["file_id"]:
        return False
    overlap = max(0, min(left["end"], right["end"]) - max(left["start"], right["start"]))
    return overlap > min(left["end"] - left["start"], right["end"] - right["start"]) * .45


def retrieve_passages(query, chunks, *, limit=8, per_file=3, semantic=False, embedder=None, offset=0):
    """Return multiple distinct passages per document, preserving exact excerpts.

    Lexical scoring examines the complete bounded index. Native semantic work
    examines at most 160 candidates, spread across documents and positions; its
    coverage is explicitly reported instead of implying exhaustive embeddings.
    """
    if type(limit) is not int or not 1 <= limit <= 100 or type(per_file) is not int or not 1 <= per_file <= 100:
        raise ValueError("Choose bounded positive passage and per-file limits.")
    if type(offset) is not int or not 0 <= offset <= 2000:
        raise ValueError("Invalid retrieval offset.")
    if not isinstance(query, str) or not query.strip():
        return {"matches": [], "method": "keyword", "examined_chunks": 0,
                "semantic_candidates": 0, "semantic_reason": "Enter a question to select passages."}
    terms = set(_tokens(query[:12000]))
    rows = list(chunks)
    token_sets = [_tokens(row["text"]) for row in rows]
    weights = {term: math.log(1 + (len(rows) + 1) / (1 + sum(term in tokens for tokens in token_sets))) for term in terms}
    ranked = []
    for row, tokens in zip(rows, token_sets):
        overlap = tokens & terms
        score = sum(weights[t] for t in overlap)
        score += .2 * sum(weights[t] for t in set(_tokens(row["name"])) & overlap)
        if overlap:
            ranked.append((score, row))
    ranked.sort(key=lambda value: (-value[0], value[1]["file_id"], value[1]["ordinal"]))
    method, count, reason, semantic_match_count = "keyword", 0, "Semantic retrieval is off.", 0
    if semantic:
        from semantic_recall import _system_embedder, cosine
        if embedder is None:
            embedder, reason = _system_embedder(query)
        else:
            reason = "Using the configured on-device sentence embedder."
        if embedder is not None:
            try:
                vector = embedder(query[:1200])
                if cosine(vector, vector) is None:
                    raise ValueError("No query embedding")
                candidates, seen = [], set()
                for _, row in ranked[:60]:
                    candidates.append(row); seen.add((row["file_id"], row["ordinal"]))
                groups = {}
                for row in rows:
                    groups.setdefault(row["file_id"], []).append(row)
                # Round robin, first/last/middle then evenly spaced offsets.
                pools = []
                for group in groups.values():
                    indexes = list(dict.fromkeys([0, len(group)-1, len(group)//2,
                        *[round(i * (len(group)-1) / 12) for i in range(13)]]))
                    pools.append([group[i] for i in indexes])
                for position in range(16):
                    for pool in pools:
                        if position < len(pool) and len(candidates) < 160:
                            row = pool[position]; ident = (row["file_id"], row["ordinal"])
                            if ident not in seen:
                                candidates.append(row); seen.add(ident)
                semantic_scores = {}
                for row in candidates:
                    score = cosine(vector, embedder(row["text"]))
                    count += 1
                    if score is not None and score >= .35:
                        semantic_scores[(row["file_id"], row["ordinal"])] = (score, row)
                # Reciprocal rank fusion avoids treating incomparable cosine and
                # keyword scores as probabilities. Exact matches remain useful.
                fused = {}
                for position, (_, row) in enumerate(ranked):
                    fused[(row["file_id"], row["ordinal"])] = [1/(20+position), row]
                for position, (_, row) in enumerate(sorted(semantic_scores.values(), key=lambda item: -item[0])):
                    ident = (row["file_id"], row["ordinal"])
                    fused.setdefault(ident, [0, row])[0] += 1/(20+position)
                ranked = sorted(fused.values(), key=lambda item: (-item[0], item[1]["file_id"], item[1]["ordinal"]))
                semantic_match_count = len(semantic_scores)
                if semantic_scores:
                    method = "keyword + on-device semantic"
                else:
                    reason = "No sentence similarities met the relevance threshold; keyword results are retained."
            except Exception:
                reason = "On-device embeddings were unavailable for this query; keyword results are retained."
    # A new result page may use the same document again. Earlier returned
    # passages stay excluded, so continuing makes measurable coverage progress.
    eligible, group, counts = [], [], {}
    for score, row in ranked:
        if any(_overlaps(row, old) for old in eligible):
            continue
        eligible.append({**row, "score": round(score, 6),
                       "citation": row["name"] + " · " + row["location"] + " · passage " + str(row["ordinal"]) +
                                   " · characters " + str(row["start"]+1) + "–" + str(row["end"])})
    pending = list(eligible)
    ordered = []
    while pending and len(ordered) < offset+limit+1:
        batch, rest, counts = [], [], {}
        for row in pending:
            if len(batch) >= limit or counts.get(row["file_id"],0) >= per_file:
                rest.append(row); continue
            batch.append(row); counts[row["file_id"]] = counts.get(row["file_id"],0)+1
        ordered.extend(batch); pending = rest
    chosen = ordered[offset:offset+limit]
    # Preserve the default per-file diversity even when a single file supplies
    # all matches. Subsequent calls retrieve the next eligible page.
    counts, page = {}, []
    for row in chosen:
        if counts.get(row["file_id"],0) >= per_file:
            break
        page.append(row); counts[row["file_id"]] = counts.get(row["file_id"],0)+1
    chosen = page
    return {"matches": chosen, "method": method, "examined_chunks": len(rows),
            "semantic_candidates": count, "semantic_reason": reason,
            "semantic_matches": semantic_match_count,
            "coverage": {"indexed_passages": len(rows), "lexical_examined": len(rows),
                         "semantic_examined": count, "semantic_limit": 160,
                         "semantic_partial": bool(semantic and count < len(rows)),
                         "returned": len(chosen), "returned_limit": limit},
            "total_matches":len(eligible), "offset":offset,
            "next_offset":offset+len(chosen) if offset+len(chosen)<len(eligible) else None}
