"""Opt-in incremental on-device conversation recall index.

Vectors are derived from existing message prefixes, in the same SQLite/vault
database, with no separate text copy, network, query persistence or grants.
Only current, eligible source messages can contribute results.
"""
import hashlib
import math
import struct

MAX_SCOPE = 2000
MAX_OWNER = 2048
BUILD_BUDGET = 48
PREFIX = 900

_SCOPE = """FROM messages m JOIN chats c ON c.id=m.chat_id
    LEFT JOIN recall_vectors v ON v.message_id=m.id AND v.owner=c.owner
    WHERE c.owner=? AND c.project=? AND c.id<>? AND c.archived=0
    AND m.status='complete' AND m.role IN ('user','assistant')"""


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS recall_vectors(
            message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
            owner TEXT NOT NULL, model_key TEXT NOT NULL, digest TEXT NOT NULL, vector BLOB);
        CREATE INDEX IF NOT EXISTS recall_vectors_owner ON recall_vectors(owner,message_id);
        CREATE TRIGGER IF NOT EXISTS recall_vector_message_changed
        AFTER UPDATE OF body,status,role,chat_id ON messages
        BEGIN DELETE FROM recall_vectors WHERE message_id=OLD.id; END;
        CREATE TRIGGER IF NOT EXISTS recall_vector_scope_changed
        AFTER UPDATE OF owner,project,archived ON chats
        WHEN OLD.owner<>NEW.owner OR OLD.project<>NEW.project OR OLD.archived<>NEW.archived
        BEGIN DELETE FROM recall_vectors WHERE message_id IN
            (SELECT id FROM messages WHERE chat_id=NEW.id); END;
    """)


def clear_owner(db, owner):
    db.execute("DELETE FROM recall_vectors WHERE owner=?", (owner,))


def _rows(db, owner, project, chat_id):
    return db.execute(
        "SELECT m.id,m.role,c.title,substr(m.body,1,?) AS passage,"
        "v.model_key,v.digest,v.vector " + _SCOPE + " ORDER BY m.id DESC LIMIT ?",
        (PREFIX, owner, project, chat_id, MAX_SCOPE)).fetchall()


def _digest(passage):
    return hashlib.sha256(passage.encode("utf-8")).hexdigest()


def _unit(vector):
    if not isinstance(vector, (list, tuple)) or not 1 <= len(vector) <= 4096:
        return None
    if any(type(n) not in (float, int) or not math.isfinite(n) for n in vector):
        return None
    scale = max(map(abs, vector))
    if scale == 0:
        return None
    scaled = [n/scale for n in vector]
    norm = math.sqrt(math.fsum(n*n for n in scaled))
    return [n/norm for n in scaled] if norm else None


def _pack(unit):
    return struct.pack("!%sf" % len(unit), *unit)


def _unpack(value, dimension):
    if not isinstance(value, bytes) or len(value) != 4*dimension:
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


def indexed_matches(db, owner, project, chat_id, query, *, embedder=None, model_key=None, limit=5):
    """Read only. Never build during context budgeting or expose stale vectors."""
    result = {"matches": [], "indexed": 0, "eligible": 0, "available": False}
    if not isinstance(query, str) or not query.strip():
        return result
    embedder, model_key = _model(query, embedder, model_key)
    if embedder is None:
        return result
    try:
        q = _unit(embedder(query[:1200]))
    except Exception:
        return result
    if q is None:
        return result
    rows = _rows(db, owner, project, chat_id)
    result.update(available=True, eligible=len(rows))
    scored = []
    for row in rows:
        passage = row["passage"]
        if row["model_key"] != model_key or not passage.strip() or row["digest"] != _digest(passage):
            continue
        vector = _unpack(row["vector"], len(q))
        if vector is None:
            continue
        result["indexed"] += 1
        score = math.fsum(a*b for a,b in zip(q,vector))
        if score >= .35:
            title = row["title"][:150] + " · " + row["role"] + " message " + str(row["id"])
            scored.append((score, row["id"], title, passage))
    scored.sort(key=lambda row: (-row[0], -row[1]))
    result["matches"] = [(title, passage) for _, _, title, passage in scored[:max(0,min(20,limit))]]
    return result


def extend_index(db, owner, project, chat_id, query, *, embedder=None, model_key=None, budget=BUILD_BUDGET):
    """Caller holds the store lock/transaction, only after an authorized turn.

    Index up to 48 new prefixes per call; unavailable vectors are marked for
    this model revision so they do not starve later messages. A model/language
    change replaces old vectors rather than mixing incompatible spaces.
    """
    if not isinstance(query, str) or not query.strip():
        return 0
    if type(budget) is not int or not 1 <= budget <= BUILD_BUDGET:
        raise ValueError("Invalid recall index budget.")
    embedder, model_key = _model(query, embedder, model_key)
    if embedder is None:
        return 0
    count = 0
    for row in _rows(db, owner, project, chat_id):
        passage = row["passage"]
        if not passage.strip():
            continue
        digest = _digest(passage)
        if row["model_key"] == model_key and row["digest"] == digest:
            continue
        try:
            unit = _unit(embedder(passage))
        except Exception:
            break
        db.execute("""INSERT INTO recall_vectors(message_id,owner,model_key,digest,vector)
            VALUES(?,?,?,?,?) ON CONFLICT(message_id) DO UPDATE SET
            owner=excluded.owner,model_key=excluded.model_key,digest=excluded.digest,vector=excluded.vector""",
            (row["id"],owner,model_key,digest,_pack(unit) if unit is not None else None))
        count += 1
        if count >= budget:
            break
    if count:
        db.execute("""DELETE FROM recall_vectors WHERE owner=? AND message_id IN
            (SELECT message_id FROM recall_vectors WHERE owner=? ORDER BY message_id DESC LIMIT -1 OFFSET ?)""",
            (owner,owner,MAX_OWNER))
    return count


def merge_matches(current, indexed, limit=5):
    """Reciprocal ranks preserve existing lexical/semantic retrieval."""
    scores = {}
    for values in (current, indexed):
        for rank,item in enumerate(values, 1):
            item = tuple(item)
            scores[item] = scores.get(item,0) + 1/(20+rank)
    return sorted(scores, key=lambda item: (-scores[item], item))[:limit]
