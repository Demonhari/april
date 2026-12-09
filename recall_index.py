"""Opt-in, bounded on-device passage recall in the conversation database.

Only vectors and source coordinates are cached: message text remains in its
original row. Edits and scope changes invalidate every passage of the message.
Long messages are sampled from beginning through end, not treated as fully
indexed. Neither a cache hit nor a historical assistant claim creates a grant.
"""
import hashlib
import math
import re
import struct

MAX_SCOPE = 2000
MAX_OWNER = 4096
MAX_TARGET_PASSAGES = 2048
MAX_MESSAGE_PASSAGES = 8
BUILD_BUDGET = 48
PASSAGE_CHARS = 900
OVERLAP = 120
# Kept for clients which used the former prefix size as a display bound.
PREFIX = PASSAGE_CHARS

_SCOPE = """FROM messages m JOIN chats c ON c.id=m.chat_id
    WHERE c.owner=? AND c.project=? AND c.id<>? AND c.archived=0
    AND m.status='complete' AND m.role IN ('user','assistant')"""
_TRIGGERS = ("recall_vector_message_changed", "recall_vector_scope_changed")
_COLUMNS = {"message_id", "owner", "model_key", "digest", "vector",
            "passage_start", "passage_end", "source_length"}


def initialize(db):
    """Atomically replace the old derived prefix cache, retaining all messages.

    A prefix vector has no reliable passage-format provenance. It is discarded
    during migration and can be rebuilt only through the existing opt-in turn
    hook. A savepoint also preserves a caller's enclosing transaction.
    """
    db.execute("SAVEPOINT recall_passage_migration")
    try:
        columns = db.execute("PRAGMA table_info(recall_vectors)").fetchall()
        names = {row[1] for row in columns}
        primary = {row[1]: row[5] for row in columns if row[5]}
        legacy = bool(columns) and (not _COLUMNS <= names or primary != {
            "message_id": 1, "passage_start": 2, "model_key": 3})
        for name in _TRIGGERS:
            db.execute("DROP TRIGGER IF EXISTS " + name)
        if legacy:
            db.execute("DROP TABLE recall_vectors")
        db.execute("""CREATE TABLE IF NOT EXISTS recall_vectors(
            message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
            owner TEXT NOT NULL, model_key TEXT NOT NULL, digest TEXT NOT NULL,
            vector BLOB, passage_start INTEGER NOT NULL CHECK(passage_start>=0),
            passage_end INTEGER NOT NULL CHECK(passage_end>passage_start),
            source_length INTEGER NOT NULL CHECK(source_length>=passage_end),
            PRIMARY KEY(message_id,passage_start,model_key))""")
        db.execute("CREATE INDEX IF NOT EXISTS recall_vectors_owner ON recall_vectors(owner,message_id)")
        db.execute("""CREATE TRIGGER recall_vector_message_changed
            AFTER UPDATE OF body,status,role,chat_id ON messages
            BEGIN DELETE FROM recall_vectors WHERE message_id=OLD.id; END""")
        # IS NOT also handles a legacy nullable scope column correctly.
        db.execute("""CREATE TRIGGER recall_vector_scope_changed
            AFTER UPDATE OF owner,project,archived ON chats
            WHEN OLD.owner IS NOT NEW.owner OR OLD.project IS NOT NEW.project
                OR OLD.archived IS NOT NEW.archived
            BEGIN DELETE FROM recall_vectors WHERE message_id IN
                (SELECT id FROM messages WHERE chat_id=NEW.id); END""")
        db.execute("RELEASE recall_passage_migration")
    except Exception:
        db.execute("ROLLBACK TO recall_passage_migration")
        db.execute("RELEASE recall_passage_migration")
        raise


def clear_owner(db, owner):
    db.execute("DELETE FROM recall_vectors WHERE owner=?", (owner,))


def passage_spans(length, *, limit=MAX_MESSAGE_PASSAGES):
    """Deterministic zero-based, end-exclusive character offsets.

    Short messages have overlapping, continuous coverage. Longer messages have
    evenly distributed samples including the final passage. Offsets count
    Unicode characters, like Python slicing and SQLite's substr, not bytes.
    """
    if type(length) is not int or length < 0 or type(limit) is not int or not 1 <= limit <= MAX_MESSAGE_PASSAGES:
        raise ValueError("Invalid passage bounds.")
    if not length:
        return []
    if length <= PASSAGE_CHARS:
        return [(0, length)]
    last = length - PASSAGE_CHARS
    continuous = math.ceil(last / (PASSAGE_CHARS - OVERLAP)) + 1
    count = min(limit, continuous)
    if count == 1:
        return [(0, PASSAGE_CHARS)]
    starts = [round(index * last / (count - 1)) for index in range(count)]
    return [(start, min(length, start + PASSAGE_CHARS)) for start in dict.fromkeys(starts)]


def _covered(spans):
    end, total = 0, 0
    for start, stop in sorted(spans):
        total += max(0, stop - max(start, end))
        end = max(end, stop)
    return total


def _plan(db, owner, project, chat_id):
    rows = db.execute("SELECT m.id,length(m.body) AS source_length " + _SCOPE +
                      " AND length(m.body)>0 ORDER BY m.id DESC LIMIT ?",
                      (owner, project, chat_id, MAX_SCOPE + 1)).fetchall()
    groups, count, characters, sampled = [], 0, 0, 0
    for row in rows[:MAX_SCOPE]:
        remaining = MAX_TARGET_PASSAGES - count
        if not remaining:
            break
        spans = passage_spans(row["source_length"])
        if len(spans) > remaining:
            # Never describe a long message as tail-sampled when only its
            # prefix would fit in the final scope slot.
            if remaining < 2:
                break
            spans = passage_spans(row["source_length"], limit=remaining)
        groups.append((row["id"], row["source_length"], spans))
        count += len(spans)
        characters += row["source_length"]
        sampled += _covered(spans)
    return groups, {"eligible": count, "eligible_messages": len(groups),
                    "examined_messages": min(len(rows), MAX_SCOPE),
                    "message_limit": MAX_SCOPE, "passage_limit": MAX_TARGET_PASSAGES,
                    "source_characters": characters, "sampled_characters": sampled,
                    "sampled_messages": sum(_covered(spans) < size for _, size, spans in groups),
                    "history_truncated": len(rows) > len(groups),
                    "sampling": "Up to eight distributed passages per message, including its end; bounded recent history.",
                    "exhaustive": False}


def _digest(passage):
    return hashlib.sha256(passage.encode("utf-8")).hexdigest()


def _unit(vector):
    if not isinstance(vector, (list, tuple)) or not 1 <= len(vector) <= 4096:
        return None
    try:
        invalid = any(type(n) not in (float, int) or not math.isfinite(n) for n in vector)
    except (ValueError, OverflowError):
        return None
    if invalid:
        return None
    scale = max(map(abs, vector))
    if scale == 0:
        return None
    scaled = [n / scale for n in vector]
    norm = math.sqrt(math.fsum(n * n for n in scaled))
    return [n / norm for n in scaled] if norm else None


def _pack(unit):
    return struct.pack("!%sf" % len(unit), *unit)


def _unpack(value, dimension):
    if not isinstance(value, bytes) or len(value) != 4 * dimension:
        return None
    return _unit(struct.unpack("!%sf" % dimension, value))


def _model(query, embedder, model_key):
    if embedder is None:
        from semantic_recall import _system_embedder
        embedder, _ = _system_embedder(query)
        model_key = getattr(embedder, "recall_model_key", None)
    if not callable(embedder) or not isinstance(model_key, str) or not 1 <= len(model_key) <= 200:
        return None, None
    return embedder, model_key


def _cached(db, owner, project, chat_id, model_key):
    # Read text at the original coordinates; never duplicate text in the cache.
    return db.execute("""SELECT v.*,m.role,substr(c.title,1,150) AS title,
        length(m.body) AS actual_length,
        substr(m.body,v.passage_start+1,v.passage_end-v.passage_start) AS passage
        FROM recall_vectors v JOIN messages m ON m.id=v.message_id
        JOIN chats c ON c.id=m.chat_id
        WHERE v.owner=? AND c.owner=? AND c.project=? AND c.id<>?
        AND c.archived=0 AND m.status='complete' AND m.role IN ('user','assistant')
        AND v.model_key=? AND v.passage_end-v.passage_start BETWEEN 1 AND ?
        ORDER BY m.id DESC,v.passage_start LIMIT ?""",
        (owner, owner, project, chat_id, model_key, PASSAGE_CHARS, MAX_OWNER)).fetchall()


def indexed_matches(db, owner, project, chat_id, query, *, embedder=None, model_key=None, limit=5):
    """Read only: validate source, offsets, digest, model revision and dimension."""
    result = {"matches": [], "hits": [], "indexed": 0, "eligible": 0, "available": False,
              "indexed_messages": 0, "exhaustive": False, "grants_changed": False}
    if not isinstance(query, str) or not query.strip():
        return result
    if type(limit) is not int or not 0 <= limit <= 20:
        raise ValueError("Invalid recall result limit.")
    embedder, model_key = _model(query, embedder, model_key)
    if embedder is None:
        return result
    try:
        from recall_queries import embed_queries
        queries, coverage = embed_queries(query, embedder, lambda value: _unit(value) is not None)
        result["query_coverage"] = coverage
        units = [_unit(vector) for _, vector in queries]
    except Exception:
        return result
    if not units:
        return result
    # A single model key has one dimension. Discard malformed mixed dimensions
    # instead of treating unrelated spaces as comparable evidence.
    dimension = len(units[0])
    if any(len(unit) != dimension for unit in units):
        return result
    groups, coverage = _plan(db, owner, project, chat_id)
    planned = {(message_id, start): (end, size) for message_id, size, spans in groups for start, end in spans}
    result.update(coverage, available=True, model_key=model_key)
    scored, indexed_ids = [], set()
    for row in _cached(db, owner, project, chat_id, model_key):
        start, end, size = row["passage_start"], row["passage_end"], row["source_length"]
        if planned.get((row["message_id"], start)) != (end, size) or size != row["actual_length"]:
            continue
        passage = row["passage"]
        if len(passage) != end - start or not passage.strip() or row["digest"] != _digest(passage):
            continue
        vector = _unpack(row["vector"], dimension)
        if vector is None:
            continue
        result["indexed"] += 1
        indexed_ids.add(row["message_id"])
        score = max(math.fsum(a * b for a, b in zip(unit, vector)) for unit in units)
        if score >= .35:
            scored.append({"message_id": row["message_id"], "role": row["role"],
                           "title": row["title"], "start": start, "end": end, "source_length": size,
                           "passage": passage, "score": round(score, 8)})
    scored.sort(key=lambda hit: (-hit["score"], -hit["message_id"], hit["start"]))
    # Neighboring windows can repeat the same evidence. Preserve diversity and
    # a maximum of two passages from one message in the outbound context.
    hits, per_message = [], {}
    for hit in scored:
        siblings = per_message.setdefault(hit["message_id"], [])
        if len(siblings) >= 2 or any(
            max(0, min(hit["end"], other["end"]) - max(hit["start"], other["start"])) >
                .5 * min(hit["end"] - hit["start"], other["end"] - other["start"])
            for other in siblings):
            continue
        if len(hits) >= limit:
            break
        hits.append(hit)
        siblings.append(hit)
    result["indexed_messages"] = len(indexed_ids)
    result["hits"] = hits
    result["matches"] = [(hit["title"] + " · " + hit["role"] + " message " + str(hit["message_id"]) +
                           " · characters %d–%d of %d" % (hit["start"] + 1, hit["end"], hit["source_length"]),
                           hit["passage"]) for hit in hits]
    return result


def extend_index(db, owner, project, chat_id, query, *, embedder=None, model_key=None, budget=BUILD_BUDGET):
    """Populate at most 48 sampled passages after an authorized turn.

    The caller holds the store lock/transaction. Null vectors are cached for
    their exact source/model so unsupported languages do not starve later
    sources. Different language/revision spaces are never compared. Sampling
    and an owner-wide cache bound prevent unbounded work or retention.
    """
    if not isinstance(query, str) or not query.strip():
        return 0
    if type(budget) is not int or not 1 <= budget <= BUILD_BUDGET:
        raise ValueError("Invalid recall index budget.")
    embedder, model_key = _model(query, embedder, model_key)
    if embedder is None:
        return 0
    groups, _ = _plan(db, owner, project, chat_id)
    cached = {(row["message_id"], row["passage_start"]): row
              for row in _cached(db, owner, project, chat_id, model_key)}
    count = 0
    for message_id, size, spans in groups:
        # Include the tail early even when the final turn budget is small.
        ordered = spans[:1] + spans[-1:] + spans[1:-1] if len(spans) > 1 else spans
        for start, end in ordered:
            row = cached.get((message_id, start))
            if row is not None and row["passage_end"] == end and row["source_length"] == size and row["actual_length"] == size:
                passage = row["passage"]
                blob = row["vector"]
                valid = blob is None or (isinstance(blob, bytes) and len(blob) % 4 == 0
                                         and _unpack(blob, len(blob) // 4) is not None)
                if valid and len(passage) == end - start and row["digest"] == _digest(passage):
                    continue
            current = db.execute("SELECT substr(m.body,?,?) AS passage,length(m.body) AS size " + _SCOPE +
                                 " AND m.id=?", (start + 1, end - start, owner, project, chat_id, message_id)).fetchone()
            if current is None or current["size"] != size:
                continue
            passage = current["passage"]
            if not passage.strip():
                unit = None
            else:
                try:
                    unit = _unit(embedder(passage))
                except Exception:
                    # A transient model error must not be persisted as a null.
                    _prune(db, owner)
                    return count
            db.execute("""INSERT INTO recall_vectors
                (message_id,owner,model_key,digest,vector,passage_start,passage_end,source_length)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(message_id,passage_start,model_key) DO UPDATE SET
                owner=excluded.owner,digest=excluded.digest,vector=excluded.vector,
                passage_end=excluded.passage_end,source_length=excluded.source_length""",
                (message_id, owner, model_key, _digest(passage), _pack(unit) if unit is not None else None, start, end, size))
            count += 1
            if count >= budget:
                _prune(db, owner)
                return count
    if count:
        _prune(db, owner)
    return count


def _prune(db, owner):
    db.execute("""DELETE FROM recall_vectors WHERE owner=? AND rowid IN
        (SELECT rowid FROM recall_vectors WHERE owner=? ORDER BY rowid DESC LIMIT -1 OFFSET ?)""",
        (owner, owner, MAX_OWNER))


def merge_matches(current, indexed, limit=5):
    """Fuse ranks without duplicating a passage solely for richer coordinates."""
    scores, items = {}, {}
    for values in (current, indexed):
        for rank, item in enumerate(values, 1):
            item = tuple(item)
            title = re.sub(r" · characters \d+–\d+ of \d+$", "", item[0])
            key = (title, item[1])
            scores[key] = scores.get(key, 0) + 1 / (20 + rank)
            if key not in items or title != item[0]:
                items[key] = item
    return [items[key] for key in sorted(scores, key=lambda key: (-scores[key], key))[:limit]]
