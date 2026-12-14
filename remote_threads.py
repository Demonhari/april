"""Local consent and append-only cursors for shared device conversations."""
import hashlib
import json
import time

from device_jobs import dialogue
from remote_worker import RemoteError


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS remote_thread_links (
        owner TEXT NOT NULL, connection TEXT NOT NULL, job_id TEXT NOT NULL,
        chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        snapshot TEXT NOT NULL, expected TEXT NOT NULL, pending INTEGER NOT NULL,
        PRIMARY KEY(owner,connection,job_id))""")


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def context_digest(pairs,spec):
    """Keep existing links valid and bind new file-bearing replies to the approved excerpt."""
    return digest([pairs,spec["reference"]] if "reference" in spec else pairs)


def snapshot(db, owner, chat_id, reviewed=None):
    row = db.execute("SELECT * FROM chats WHERE owner=? AND id=?", (owner,chat_id)).fetchone()
    if not row or dict(row).get("archived"):
        return None
    messages = db.execute("SELECT id,role,body,status FROM messages WHERE chat_id=? ORDER BY id",
                          (chat_id,)).fetchall()
    if not messages or messages[-1]["role"]!="assistant" or messages[-1]["status"]!="complete":
        return None
    if reviewed is not None:
        recent = messages[-2*len(reviewed):]
        if len(recent)!=2*len(reviewed):
            return None
        for msg, (role, body) in zip(recent, (entry for pair in reviewed for entry in
                                               (("user",pair["question"]),("assistant",pair["answer"])))):
            actual = msg["body"]
            if len(actual)>6000:
                actual = actual[:5980]+" [excerpt]"
            if msg["role"]!=role or msg["status"]!="complete" or actual.strip()!=body:
                return None
    return digest([dict(row).get("project"),[tuple(m) for m in messages]])


def prepare(store, owner, chat_id, spec):
    if not isinstance(chat_id,str) or not spec.get("dialogue"):
        raise RemoteError("Choose a saved conversation and review the shared text.")
    with store.lock:
        stamp = snapshot(store.db,owner,chat_id,spec["dialogue"])
    if not stamp:
        raise RemoteError("Open an active saved chat and review its latest completed exchanges.")
    return chat_id,stamp,digest(spec)


def remember(db, owner, connection, job, grant):
    chat, stamp, expected = grant
    db.execute("""INSERT INTO remote_thread_links
        SELECT ?,?,?,id,?,?,1 FROM chats WHERE owner=? AND id=?""",
        (owner,connection,job,stamp,expected,owner,chat))


def destination(db, owner, connection, result):
    """Only the authorized root or a reply to its exact shared history may append."""
    if result["state"]!="completed" or not result["spec"].get("dialogue"):
        return None
    mobile = result.get("source")=="mobile"
    parent = result.get("parent_id") if mobile else result["id"]
    if not isinstance(parent,str) or not parent:
        return None
    row = db.execute("""SELECT * FROM remote_thread_links
        WHERE owner=? AND connection=? AND job_id=? AND pending=?""",
        (owner,connection,parent,int(not mobile))).fetchone()
    if not row:
        return None
    spec=result["spec"]
    expected = context_digest(spec["dialogue"],spec) if mobile else digest(spec)
    if row["expected"]!=expected or snapshot(db,owner,row["chat_id"])!=row["snapshot"]:
        return None
    return row["chat_id"]


def advance(db, owner, connection, chat, result):
    db.execute("UPDATE chats SET updated=? WHERE owner=? AND id=?",(time.time(),owner,chat))
    pairs = dialogue(result)["dialogue"]
    cleaned = [{k:v.strip() for k,v in pair.items()} for pair in pairs]
    db.execute("""INSERT OR REPLACE INTO remote_thread_links VALUES(?,?,?,?,?,?,0)""",
        (owner,connection,result["id"],chat,snapshot(db,owner,chat),context_digest(cleaned,result["spec"])))


def ordered(candidates, parents):
    """Walk mobile dependencies first, even when timestamps tie. Bound cycles."""
    pending = set(candidates)
    for ident in candidates:
        path = []
        while ident in pending:
            pending.remove(ident)
            path.append(ident)
            ident = parents.get(ident)
        yield from reversed(path)
