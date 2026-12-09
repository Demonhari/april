"""Optional on-device sentence similarity using Apple's installed NLEmbedding.

No API, model download, asset request, filesystem traversal or external service.
If the framework or language embedding is unavailable, callers retain keyword
recall and explicitly report that mode. Calls into shared Apple models are
serialized, as required by the Natural Language API.

Apple API references:
https://developer.apple.com/documentation/naturallanguage/nlembedding/sentenceembedding(for:)
https://developer.apple.com/documentation/naturallanguage/nlembedding/vectorforstring:
"""
import math
import sys
import threading
from recall_queries import embed_queries, model_query

_MODEL_LOCK = threading.RLock()


def _system_embedder(query=""):
    if sys.platform != "darwin":
        return None, "On-device sentence embeddings require macOS."
    try:
        from NaturalLanguage import NLEmbedding, NLLanguageRecognizer
        with _MODEL_LOCK:
            language = NLLanguageRecognizer.dominantLanguageForString_(model_query(query)[:1000]) if query else "en"
            language = str(language or "en")
            model = NLEmbedding.sentenceEmbeddingForLanguage_(language)
        if model is None or not hasattr(model,"vectorForString_"):
            return None, "No installed sentence embedding is available for this language."
        def embed(text):
            with _MODEL_LOCK:
                sample = text[:1200]
                detected = NLLanguageRecognizer.dominantLanguageForString_(sample)
                # Apple's language-specific sentence models do not promise a
                # shared translation space. A numeric vector alone must not
                # turn a differently detected language into semantic evidence.
                # Unknown language remains the model's decision (names/code).
                if detected and str(detected) != language:
                    return None
                vector = model.vectorForString_(sample)
                return None if vector is None else [float(n) for n in vector]
        embed.recall_language = language
        embed.recall_cross_language = False
        # Persistence requires a stable native model identity. Unknown
        # framework revisions can still be used for ephemeral similarity.
        try:
            import platform
            embed.recall_model_key = "apple-nl:%s:%s:%s:%s" % (
                language, int(model.revision()), int(model.dimension()), platform.mac_ver()[0])
        except Exception:
            pass
        return embed, "Using installed macOS %s sentence embeddings; other languages retain keyword recall. No model download." % language
    except Exception:
        return None, "The macOS Natural Language sentence embedding is unavailable."


def availability(query=""):
    embed, reason = _system_embedder(query if isinstance(query, str) else "")
    return {"mode": "semantic" if embed else "keyword", "available": bool(embed), "reason": reason,
            "language": getattr(embed, "recall_language", None), "cross_language": False}


def cosine(a, b):
    if not isinstance(a, (list, tuple)) or not isinstance(b, (list, tuple)) or not a or len(a) != len(b) or len(a) > 4096:
        return None
    try:
        invalid = any(type(v) not in (int, float) or not math.isfinite(v) for v in (*a, *b))
    except (ValueError, OverflowError):
        return None
    if invalid:
        return None
    scale_a, scale_b = max(map(abs, a)), max(map(abs, b))
    if not scale_a or not scale_b:
        return None
    left, right = [v / scale_a for v in a], [v / scale_b for v in b]
    denom = math.sqrt(math.fsum(v*v for v in left)) * math.sqrt(math.fsum(v*v for v in right))
    return max(-1., min(1., math.fsum(x*y for x, y in zip(left, right)) / denom))


def score_candidates(query, texts, *, enabled=False, embedder=None, threshold=0.45, limit=160):
    """Explain a bounded optional local lookup without persisting vectors.

    Scores express similarity, never factual confidence or multilingual model
    coverage. Invalid vectors and unsupported languages retain lexical recall.
    The caller supplies already account/scope/expiry-filtered candidate text.
    """
    values = list(texts)
    result = {"mode": "keyword", "scores": {}, "requested": bool(enabled or embedder),
              "candidates": len(values), "examined": 0, "usable_vectors": 0,
              "limit": limit, "truncated": False,
              "reason": "On-device similarity is off; using local keyword and shared-language concepts.",
              "language_note": "Installed language embeddings are not assumed to translate between languages."}
    if not enabled and embedder is None:
        return result
    if not isinstance(query, str) or not query.strip():
        result["reason"] = "Enter a request to check sentence similarity."
        return result
    if embedder is None:
        embedder, result["reason"] = _system_embedder(query)
    else:
        result["reason"] = "Using the explicitly supplied local embedding function."
    if embedder is None:
        return result
    result["model_language"] = getattr(embedder, "recall_language", None)
    result["cross_language"] = bool(getattr(embedder, "recall_cross_language", False))
    try:
        query_vectors, result["query_coverage"] = embed_queries(query, embedder, lambda value: cosine(value, value) is not None)
        if not query_vectors:
            result["reason"] = "No usable query embedding; using keyword recall."
            return result
        for index, value in enumerate(values[:limit]):
            result["examined"] += 1
            candidate = embedder(value[:1200])
            scores = [score for _, vector in query_vectors if (score := cosine(vector, candidate)) is not None]
            if scores:
                score = max(scores)
                result["usable_vectors"] += 1
                if score >= threshold:
                    result["scores"][index] = round(score, 6)
        result["truncated"] = len(values) > limit
        if result["scores"]:
            result["mode"] = "semantic"
        else:
            result["reason"] = "No sentence similarities met the relevance threshold; using keyword recall."
    except Exception:
        # Do not expose framework exception strings or claim partial model work
        # as a successful retrieval mode.
        result["scores"] = {}
        result["reason"] = "Local sentence similarity could not finish; using keyword recall."
    return result


def rerank_recall(query, rows, keyword_matches, limit=5, embedder=None):
    """Rerank bounded keyword/recent passages and retrieve semantic-only matches.

The injected embedder supports deterministic offline tests. At most 160
passages are embedded per request, keeping work bounded on Intel Macs.
"""
    fallback = {"mode": "keyword", "matches": list(keyword_matches)[:limit],
                "reason": "Keyword recall; no usable local sentence similarities."}
    if not isinstance(query, str) or not query.strip():
        return fallback
    if embedder is None:
        embedder, fallback["reason"] = _system_embedder(query)
    if embedder is None:
        return fallback
    candidates = list(keyword_matches)[:30]
    seen = set(candidates)
    # Include passages without a shared word so this can find paraphrases;
    # recent history is an explicitly bounded candidate pool, not all history.
    # Keep recent context but reserve half the history slots for older
    # candidates, including relevant older lexical hits. Visit one position
    # per message before adding middle/end windows from the same message.
    rows = list(rows)
    historical = [r for r in rows if dict(r).get("_semantic_sample")]
    regular = [r for r in rows if not dict(r).get("_semantic_sample")]
    sampled = regular[:40]
    tail = regular[40:]
    # Explicitly reserve capacity for non-lexical old messages, rather than
    # accidentally sampling them out a second time.
    slots = 40 - min(40, len(historical))
    if slots > 0 and tail:
        count = min(slots, len(tail))
        sampled.extend(tail[round(i * (len(tail)-1) / max(1,count-1))] for i in range(count))
    sampled.extend(historical[:40])
    windows = []
    for row in sampled:
        title, body = row["title"][:220], row["body"][:50000]
        windows.append([(title, body[start:start+900]) for start in
                        dict.fromkeys((0, max(0, len(body)//2-450), max(0, len(body)-900)))])
    for position in range(3):
        for group in windows:
            if len(candidates) >= 160:
                break
            if position < len(group):
                item = group[position]
                if item[1].strip() and item not in seen:
                    candidates.append(item)
                    seen.add(item)
        if len(candidates) >= 160:
            break
    try:
        query_vectors, coverage = embed_queries(query, embedder, lambda value: cosine(value, value) is not None)
        fallback["query_coverage"] = coverage
        if not query_vectors:
            return fallback
        scored = []
        # Identical text may appear in several conversations. Reuse its vector
        # only within this explicitly scoped lookup; no cross-account cache,
        # persistent vector index or additional data retention is introduced.
        vectors = dict(query_vectors)
        for title, passage in candidates:
            sample = passage[:1200]
            if sample not in vectors:
                vectors[sample] = embedder(sample)
            scores = [score for _, vector in query_vectors if (score := cosine(vector, vectors[sample])) is not None]
            score = max(scores) if scores else None
            if score is not None and score >= 0.35:
                scored.append((score, title, passage))
        if not scored:
            # A usable query vector alone is not evidence that semantic
            # retrieval worked for this language or these historical passages.
            return fallback
        # Rank fusion retains direct keyword evidence while admitting genuine
        # paraphrases, instead of discarding lexical matches for raw cosine.
        ordered = sorted(scored, key=lambda value: value[0], reverse=True)
        fused = {(title, passage): 1 / (20 + rank) for rank, (_, title, passage) in enumerate(ordered, 1)}
        for rank, item in enumerate(keyword_matches, 1):
            fused[item] = fused.get(item, 0) + 1 / (20 + rank)
        best, sources = [], {}
        for title, passage in sorted(fused, key=lambda item: (-fused[item], item)):
            if sources.get(title,0) >= 3 or (title,passage) in best:
                continue
            sources[title]=sources.get(title,0)+1
            best.append((title, passage))
            if len(best) >= limit:
                break
        for title, passage in keyword_matches:
            if len(best) >= limit:
                break
            if sources.get(title,0)<3 and (title,passage) not in best:
                best.append((title, passage))
                sources[title]=sources.get(title,0)+1
        return {"mode": "semantic", "matches": best, "method": "keyword + on-device semantic",
                "reason": "Combined lexical and installed sentence similarity ranks.",
                "semantic_candidates": len(candidates), "semantic_matches": len(scored),
                "query_coverage": coverage,
                "candidate_limit": 160, "history_rows_examined": len(sampled),
                "history_rows_available": len(rows), "truncated": len(rows) > 80 or len(candidates) >= 160}
    except Exception:
        return fallback


def related_pairs(texts, *, enabled=False, embedder=None, threshold=.86, limit=80):
    """Find candidate paraphrases for human review with at most 80 vectors.

    Each candidate is embedded once. Different scripts are not compared, and
    installed-language availability is reported instead of downloading a model.
    The output is never a declaration of equivalence or factual correctness.
    """
    values = list(texts)
    if type(limit) is not int or not 1 <= limit <= 80:
        raise ValueError("Use a memory similarity limit between one and eighty.")
    result = {"pairs": [], "examined": 0, "usable_vectors": 0, "limit": limit,
              "truncated": len(values) > limit, "mode": "keyword",
              "reason": "On-device related-memory matching is off."}
    if not enabled and embedder is None:
        return result
    groups = {}
    for index, text in enumerate(values[:limit]):
        if not isinstance(text, str):
            continue
        script = "latin"
        # Avoid suggesting cross-language equivalence from unrelated vector
        # spaces. Native language detection still chooses each group's model.
        for name, low, high in (("malayalam", 0x0D00, 0x0D7F), ("tamil", 0x0B80, 0x0BFF),
                                ("devanagari", 0x0900, 0x097F)):
            if any(low <= ord(char) <= high for char in text):
                script = name
                break
        groups.setdefault(script, []).append((index, text))
    unavailable = 0
    for rows in groups.values():
        local, _ = (embedder, "Explicit local embedding") if embedder else _system_embedder(rows[0][1])
        if local is None:
            unavailable += 1
            continue
        try:
            vectors = []
            for index, text in rows:
                result["examined"] += 1
                vector = local(text[:1200])
                if cosine(vector, vector) is not None:
                    vectors.append((index, vector))
                    result["usable_vectors"] += 1
            for position, (left, vector) in enumerate(vectors):
                for right, other in vectors[position + 1:]:
                    score = cosine(vector, other)
                    if score is not None and score >= threshold:
                        result["pairs"].append({"left": left, "right": right, "similarity": round(score, 6)})
        except Exception:
            # Keep lexical review available; do not expose framework errors or
            # retain an incomplete batch of semantic pair suggestions.
            result.update(pairs=[], mode="keyword", reason="Related-memory similarity failed; using wording matches.")
            return result
    result["pairs"].sort(key=lambda pair: (-pair["similarity"], pair["left"], pair["right"]))
    result["pairs"] = result["pairs"][:100]
    result["mode"] = "semantic" if result["usable_vectors"] else "keyword"
    result["reason"] = ("Bounded installed sentence similarity; candidate relationships require owner review."
                        if result["usable_vectors"] else "No usable installed language embedding; using wording matches.")
    result["unavailable_language_groups"] = unavailable
    return result
