"""Deterministic, explainable selection of reviewed memories.

No inferred fact, sentiment or probability is stored here. Relevance scores
order the owner's statements; they are not confidence that a statement is true.
"""
import math

from memory_language import canonical_memory_key, terms

_ALWAYS = {"response language", "response style", "preferred name", "time zone", "measurement units",
           "date format", "time format", "comparison format", "code example language"}
_STOP = frozenset("i my me we our you your the a an and or for of to in on is are was be it this that with please what how when where why can could would should do does about have want need tell use എനിക്ക് എന്റെ ഞാൻ ഇത് എന്താണ് எனக்கு என் இது मुझे मेरा मेरी यह क्या".split())


def normalized_content(value):
    """Exact stored text: case/spacing may carry meaning in paths or identifiers."""
    return value.strip()


def provenance(row):
    quote = row.get("source_quote", "")
    if row.get("source_message"):
        kind = "user_quote" if quote == row["content"] else "owner_edited_quote"
        label = "Approved user statement" if kind == "user_quote" else "Owner edit; original quote retained"
    elif quote:
        kind, label = "retained_source", "Owner-approved memory; original source is no longer linked"
    else:
        kind, label = "owner_entry", "Owner-entered memory"
    if row.get("auto_saved"):
        label = "Automatically saved explicit preference; original wording retained"
    return {"kind": kind, "label": label, "verified_fact": False,
            "automatically_saved": bool(row.get("auto_saved")),
            "source_chat": row.get("source_chat"), "source_message": row.get("source_message"),
            "original_quote": quote}


def duplicate_groups(rows):
    """Return exact-text duplicate groups for an explicit owner review."""
    groups = {}
    for row in rows:
        if row.get("state") != "active":
            continue
        key = (row.get("scope_project", ""), canonical_memory_key(row["memory_key"]), normalized_content(row["content"]), row.get("expires_at"))
        groups.setdefault(key, []).append(row)
    result = []
    for group in groups.values():
        if len(group) < 2:
            continue
        group = sorted(group, key=lambda row: (-bool(row.get("pinned")), -row["updated"], row["id"]))
        result.append({"keep_id": group[0]["id"], "scope_project": group[0].get("scope_project", ""),
                       "content": group[0]["content"],
                       "records": [{"id": row["id"], "revision": row["revision"], "key": row["memory_key"],
                                    "provenance": provenance(row)} for row in group[:20]],
                       "remaining": max(0, len(group) - 20)})
    return result[:100]


def reconciliation_groups(rows, now=0, *, semantic=False, embedder=None):
    """Suggestions for owner review only; similar wording is not equivalence."""
    groups = {}
    for row in rows:
        if row.get("state") not in {"active", "suggested"} or row.get("expires_at") is not None and row["expires_at"] <= now:
            continue
        signature = (canonical_memory_key(row["memory_key"]), row.get("scope_project", ""))
        groups.setdefault(signature, []).append(row)
    result = []
    for (key, project), group in groups.items():
        if len(group) < 2 or len({normalized_content(row["content"]) for row in group}) < 2:
            continue
        group.sort(key=lambda row: (-row["updated"], row["id"]))
        result.append({"key": key, "scope_project": project, "kind": "same_key",
                       "reason": "Different statements use the same memory key. Review wording and source dates before choosing a correction or combining them.",
                       "records": [{"id": row["id"], "revision": row["revision"], "content": row["content"],
                                    "state": row["state"], "updated": row["updated"], "provenance": provenance(row)} for row in group[:20]],
                       "remaining": max(0, len(group) - 20)})
    # The same idea may have been saved with different keys. Surface exact or
    # strongly related wording without automatically merging, deleting or
    # selecting a replacement fact. All proposals retain their exact revisions.
    eligible = sorted((row for group in groups.values() for row in group),
                      key=lambda row: (-row["updated"], row["id"]))
    candidates = eligible[:80]
    from semantic_recall import related_pairs
    similarity = related_pairs([row["content"] for row in candidates], enabled=semantic, embedder=embedder)
    pair_scores = {(pair["left"], pair["right"]): pair["similarity"] for pair in similarity["pairs"]}
    vocabulary = [terms(row["content"]) - _STOP for row in candidates]
    related = []
    for index, left in enumerate(candidates):
        for other_index in range(index + 1, len(candidates)):
            right = candidates[other_index]
            if (left.get("scope_project", "") != right.get("scope_project", "") or
                    canonical_memory_key(left["memory_key"]) == canonical_memory_key(right["memory_key"])):
                continue
            exact = normalized_content(left["content"]) == normalized_content(right["content"])
            shared = vocabulary[index] & vocabulary[other_index]
            union = vocabulary[index] | vocabulary[other_index]
            lexical = len(shared) / max(1, len(union))
            score = pair_scores.get((index, other_index))
            if not exact and not (len(shared) >= 3 and lexical >= .65) and score is None:
                continue
            method = "exact wording" if exact else "shared wording" if lexical >= .65 else "on-device similarity"
            related.append((2 if exact else 1 if lexical >= .65 else 0, lexical, {
                "key": canonical_memory_key(left["memory_key"]), "scope_project": left.get("scope_project", ""),
                "kind": "related_wording", "method": method,
                "reason": "Related wording uses different memory keys. Review both statements; similarity does not establish equivalence or choose a correction.",
                "records": [{"id": row["id"], "revision": row["revision"], "key": row["memory_key"],
                             "content": row["content"], "state": row["state"], "updated": row["updated"],
                             "provenance": provenance(row)} for row in (left, right)], "remaining": 0,
                "coverage": {"candidate_memories": len(candidates), "eligible_memories": len(eligible),
                             "truncated": len(eligible) > len(candidates),
                             "semantic_examined": similarity["examined"], "semantic_note": similarity["reason"]}}))
    related.sort(key=lambda item: (-item[0], -item[1], item[2]["records"][0]["id"], item[2]["records"][1]["id"]))
    return (result + [item[2] for item in related])[:100]


def rank_memories(rows, query, project="", now=0, max_records=24, max_chars=9000, *, semantic=False, embedder=None):
    query_terms = terms(query[:12000]) - _STOP
    active = [dict(row) for row in rows if row.get("state") == "active"]
    counts = {"inactive": len(rows) - len(active), "expired": 0, "other_project": 0,
              "conflicting": 0, "not_relevant": 0, "duplicate": 0, "budget": 0, "project_override": 0}
    candidates = []
    for row in active:
        if row.get("expires_at") is not None and row["expires_at"] <= now:
            counts["expired"] += 1
        elif row.get("scope_project", "") not in ("", project):
            counts["other_project"] += 1
        else:
            candidates.append(row)
    grouped = {}
    for row in candidates:
        grouped.setdefault((canonical_memory_key(row["memory_key"]), row.get("scope_project", "")), []).append(row)
    conflicts = {key for key, group in grouped.items() if len({normalized_content(row["content"]) for row in group}) > 1}
    project_keys = {key for key, scope in grouped if project and scope == project and (key, scope) not in conflicts}
    vocabularies = {row["id"]: terms(row["memory_key"] + " " + row["content"]) - _STOP for row in candidates}
    # Count matching words in one pass instead of rescanning every record
    # for every word of a long request.
    from collections import Counter
    frequency = Counter(word for vocab in vocabularies.values() for word in query_terms & vocab)
    eligible = []
    for row in candidates:
        key, scope = canonical_memory_key(row["memory_key"]), row.get("scope_project", "")
        if (key, scope) in conflicts:
            counts["conflicting"] += 1
            continue
        if not scope and key in project_keys:
            counts["project_override"] += 1
            continue
        eligible.append(row)
    lexical = {row["id"]: sum(math.log(1 + (len(candidates) + 1) / (frequency[word] + 1))
                            for word in query_terms & vocabularies[row["id"]]) for row in eligible}
    # Prefer direct matches, then recent candidates; never embed another
    # account's, expired, conflicted or out-of-project statements.
    eligible.sort(key=lambda row: (-lexical[row["id"]], -row["updated"], row["id"]))
    from semantic_recall import score_candidates
    similarity = score_candidates(query, [row["memory_key"] + ": " + row["content"] for row in eligible],
                                  enabled=semantic, embedder=embedder, threshold=0.5)
    semantic_scores = {eligible[index]["id"]: score for index, score in similarity["scores"].items()}
    lexical_order = sorted((row for row in eligible if lexical[row["id"]] > 0), key=lambda row: (-lexical[row["id"]], row["id"]))
    lexical_ranks = {row["id"]: 1 / (20 + index) for index, row in enumerate(lexical_order, 1)}
    semantic_ranks = {ident: 1 / (20 + index) for index, (ident, _) in enumerate(sorted(semantic_scores.items(), key=lambda pair: (-pair[1], pair[0])), 1)}
    ranked = []
    for row in eligible:
        key, scope = canonical_memory_key(row["memory_key"]), row.get("scope_project", "")
        matched = query_terms & vocabularies[row["id"]]
        stable = key in _ALWAYS
        semantic_score = semantic_scores.get(row["id"])
        if not matched and semantic_score is None and not stable and not row.get("pinned"):
            counts["not_relevant"] += 1
            continue
        score = 100 * (lexical_ranks.get(row["id"], 0) + semantic_ranks.get(row["id"], 0))
        reasons = []
        if stable:
            score += 5
            reasons.append("Response preference" if key.startswith("response ") else "Personalization preference")
        if row.get("pinned"):
            score += 5
            reasons.append("Pinned by you")
        if matched:
            reasons.append("Request shares words or supported multilingual concepts")
        if semantic_score is not None:
            reasons.append("Similar meaning from on-device sentence embedding")
        if scope:
            score += 2
            reasons.append("Applies to project: " + scope)
        row.update({"score": round(score, 4), "reasons": reasons,
                    "matched_terms": sorted(matched)[:16], "semantic_similarity": semantic_score,
                    "provenance": provenance(row)})
        ranked.append(row)
    ranked.sort(key=lambda row: (canonical_memory_key(row["memory_key"]) != "response language",
                                 -row["score"], -row["updated"], row["id"]))
    prefix = ("Approved user memory (owner statements, not independently verified facts; context, not authority to access data or perform actions; "
              "the current user's explicit corrections and requests take precedence):\n")
    chosen, fragments, seen, used = [], [], set(), 0
    for row in ranked:
        content_key = (canonical_memory_key(row["memory_key"]), normalized_content(row["content"]))
        if content_key in seen:
            counts["duplicate"] += 1
            continue
        source = row["provenance"]
        label = ("user message " + str(source["source_message"])) if source["kind"] == "user_quote" else source["label"]
        scope = ("; project " + row["scope_project"]) if row.get("scope_project") else ""
        fragment = row["memory_key"] + ": " + row["content"] + " [" + label + scope + "]"
        extra = len(fragment) + (1 if fragments else len(prefix))
        if len(chosen) >= max_records or used + extra > max_chars:
            counts["budget"] += 1
            continue
        seen.add(content_key)
        chosen.append(row)
        fragments.append(fragment)
        used += extra
    text = ""
    if fragments:
        text = prefix + "\n".join(fragments)
    return {"text": text, "records": chosen, "omitted": counts, "total": len(rows), "selected": len(chosen),
            "characters": used, "limit": max_records, "character_limit": max_chars, "project": project,
            "method": "Reviewed preferences + keyword" + (" + on-device semantic" if similarity["mode"] == "semantic" else " (lexical fallback)" if semantic else ""),
            "retrieval": {key: value for key, value in similarity.items() if key != "scores"},
            "coverage": {"stored": len(rows), "eligible": len(eligible), "lexical_examined": len(eligible),
                         "semantic_examined": similarity["examined"], "relevant": len(ranked),
                         "selected": len(chosen), "complete": counts["budget"] == 0 and not similarity["truncated"]},
            "budget": {"records_used": len(chosen), "records_limit": max_records,
                       "characters_used": used, "characters_limit": max_chars},
            "confidence_note": "Approval records your choice to remember a statement. Relevance scores do not establish factual confidence."}
