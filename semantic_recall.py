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

_MODEL_LOCK = threading.RLock()


def _system_embedder(query=""):
    if sys.platform != "darwin":
        return None, "On-device sentence embeddings require macOS."
    try:
        from NaturalLanguage import NLEmbedding, NLLanguageRecognizer
        with _MODEL_LOCK:
            language = NLLanguageRecognizer.dominantLanguageForString_(query[:1000]) if query else "en"
            model = NLEmbedding.sentenceEmbeddingForLanguage_(language or "en")
        if model is None or not hasattr(model,"vectorForString_"):
            return None, "No installed sentence embedding is available for this language."
        def embed(text):
            with _MODEL_LOCK:
                vector = model.vectorForString_(text[:1200])
                return None if vector is None else [float(n) for n in vector]
        return embed, "Using installed macOS sentence embeddings; no model download."
    except Exception:
        return None, "The macOS Natural Language sentence embedding is unavailable."


def availability(query=""):
    embed, reason = _system_embedder(query if isinstance(query, str) else "")
    return {"mode": "semantic" if embed else "keyword", "available": bool(embed), "reason": reason}


def cosine(a, b):
    if not isinstance(a, (list, tuple)) or not isinstance(b, (list, tuple)) or not a or len(a) != len(b) or len(a) > 4096:
        return None
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in (*a, *b)):
        return None
    denom = math.sqrt(sum(v*v for v in a)) * math.sqrt(sum(v*v for v in b))
    if not denom or not math.isfinite(denom):
        return None
    return sum(x*y for x, y in zip(a, b)) / denom


def rerank_recall(query, rows, keyword_matches, limit=5, embedder=None):
    """Rerank bounded keyword/recent passages and retrieve semantic-only matches.

The injected embedder supports deterministic offline tests. At most 160
passages are embedded per request, keeping work bounded on Intel Macs.
"""
    fallback = {"mode": "keyword", "matches": list(keyword_matches)[:limit]}
    if not isinstance(query, str) or not query.strip():
        return fallback
    if embedder is None:
        embedder, _ = _system_embedder(query)
    if embedder is None:
        return fallback
    candidates = list(keyword_matches)[:30]
    seen = set(candidates)
    # Include passages without a shared word so this can find paraphrases;
    # recent history is an explicitly bounded candidate pool, not all history.
    for row in rows[:80]:
        title, body = row["title"][:220], row["body"][:50000]
        for start in dict.fromkeys((0, max(0, len(body)//2-450), max(0, len(body)-900))):
            item = (title, body[start:start+900])
            if item[1].strip() and item not in seen:
                candidates.append(item)
                seen.add(item)
            if len(candidates) >= 160:
                break
        if len(candidates) >= 160:
            break
    try:
        query_vector = embedder(query[:1200])
        if cosine(query_vector, query_vector) is None:
            return fallback
        scored = []
        for title, passage in candidates:
            score = cosine(query_vector, embedder(passage))
            if score is not None and score >= 0.35:
                scored.append((score, title, passage))
        if not scored:
            # A usable query vector alone is not evidence that semantic
            # retrieval worked for this language or these historical passages.
            return fallback
        best, sources = [], {}
        for _, title, passage in sorted(scored, key=lambda value: value[0], reverse=True):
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
        return {"mode": "semantic", "matches": best}
    except Exception:
        return fallback
