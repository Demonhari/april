"""Explicit local conversation transfers. Commit and verify the new store first."""
import hashlib
import json
import sqlite3
import time
import unicodedata

from chat import ChatError
from storage_vault import VaultError

# Derived annotations are intentionally rebuilt in the new privacy scope. No
# credentials, memory grants, queued work, approvals or runtime handles migrate.
_DERIVED = {"conversation_summaries", "context_diagnostics", "completion_notifications",
            "message_editions", "recall_vectors", "context_reads"}
_MOVED = {"messages", "message_files", "draft_documents", "draft_revisions",
          "generated_images", "work_runs", "work_steps", "work_plans"}
_MAX_BYTES = 64 * 1024 * 1024


def _marker(owner, ident):
    return hashlib.sha256((owner + "\x00" + ident).encode()).digest()


def _mask_synced_chat(db, owner, ident):
    """Prevent older encrypted sync snapshots reintroducing a moved chat on this Mac."""
    db.execute("CREATE TABLE IF NOT EXISTS moved_chat_ids(marker BLOB PRIMARY KEY)")
    ids = {ident}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_sync_objects'").fetchone():
        ids.update(row[0] for row in db.execute("""SELECT global_id FROM project_sync_objects
                   WHERE owner=? AND kind='chat' AND local_id=?""", (owner, ident)))
    db.executemany("INSERT OR IGNORE INTO moved_chat_ids VALUES(?)",
                   [(_marker(owner, entry),) for entry in ids])


def sync_filter(db, owner, payload):
    """Remove only the former identifiers and their direct children, leaving other work intact."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='moved_chat_ids'").fetchone():
        return payload
    hidden = {chat["id"] for chat in payload["chats"]
              if db.execute("SELECT 1 FROM moved_chat_ids WHERE marker=?",
                            (_marker(owner, chat["id"]),)).fetchone()}
    if not hidden:
        return payload
    filtered = {**payload, "chats": [chat for chat in payload["chats"] if chat["id"] not in hidden]}
    for key in ("documents", "images", "space"):
        filtered[key] = [row for row in payload.get(key, []) if row["chat_id"] not in hidden]
    return filtered


def _guard_links(db, chat_id):
    # Future linked tables should prevent a move until their contents have a
    # supported transfer path. Never allow a cascade to remove unhandled data.
    links = db.execute("""SELECT s.name, fk."from", fk."table" FROM sqlite_master s,
                        pragma_foreign_key_list(s.name) fk WHERE s.type='table'
                        AND fk."table" IN ('chats','messages','work_runs','draft_documents')""")
    indirect = db.execute("""SELECT name, 'chat_id', 'chats' FROM sqlite_master WHERE type='table'
                          AND name IN ('schedules','monitor_events','memory_profile_drafts')""")
    for table, column, parent in links.fetchall() + indirect.fetchall():
        if table in _DERIVED | _MOVED:
            continue
        if table == "task_followups":
            # Applied input already lives in the transcript. Pending text has
            # no other copy and needs to be handled in its original scope.
            if db.execute("SELECT 1 FROM task_followups WHERE chat_id=? AND status='pending'", (chat_id,)).fetchone():
                raise ChatError("Resolve pending follow-ups before moving this chat.")
            continue
        name = '"' + table.replace('"', '""') + '"'
        field = '"' + column.replace('"', '""') + '"'
        target = "=?" if parent == "chats" else " IN (SELECT id FROM " + parent + " WHERE chat_id=?)"
        if db.execute("SELECT 1 FROM " + name + " WHERE " + field + target + " LIMIT 1", (chat_id,)).fetchone():
            raise ChatError("This chat has linked records (" + table + "). Move an independent branch instead. "
                            "The linked original would remain in its current location.")


def _plan(row, mapping):
    """Translate both live and historical evidence links within their exact run."""
    account, run_id, revision, goal, items, history, updated = row
    try:
        steps = json.loads(items)
        prior = json.loads(history)
        for group in [steps, *(entry["items"] for entry in prior)]:
            for item in group:
                item["evidence_ids"] = [mapping[(run_id, ident)] for ident in item["evidence_ids"]]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ChatError("A task plan cannot be moved without its original evidence.") from exc
    return (account,run_id,revision,goal,json.dumps(steps,ensure_ascii=False),
            json.dumps(prior,ensure_ascii=False),updated)


def _read(store, owner, chat_id):
    chat = store._require(owner, chat_id)
    db = store.db
    _guard_links(db, chat_id)
    size = 0

    def collect(query):
        nonlocal size
        rows = []
        for row in db.execute(query, (chat_id,)):
            size += sum(len(v.encode()) if isinstance(v, str) else len(v) if isinstance(v, bytes)
                        else 8 for v in row)
            if len(rows) >= 10000 or size > _MAX_BYTES:
                raise ChatError("This conversation exceeds the 64 MiB or 10,000-row transfer limit.")
            rows.append(tuple(row))
        return rows

    messages = collect("""SELECT role,body,status,data FROM messages m
        LEFT JOIN message_files f ON f.message_id=m.id WHERE m.chat_id=? ORDER BY m.id""")
    if any(row[2] == "streaming" for row in messages):
        raise ChatError("Wait for this conversation to finish.")
    docs = collect("""SELECT owner,id,title,body,revision,created,updated FROM draft_documents
                       WHERE chat_id=? ORDER BY id""")
    revisions = collect("""SELECT * FROM draft_revisions WHERE document_id IN
        (SELECT id FROM draft_documents WHERE chat_id=?) ORDER BY document_id,revision""")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    images = collect("""SELECT owner,id,prompt,model,mime,data,created FROM generated_images
                        WHERE chat_id=? ORDER BY id""") if "generated_images" in tables else []
    runs = collect("""SELECT owner,id,status,started,updated,checkpoint,work_id,execution_thread FROM work_runs
                       WHERE chat_id=? ORDER BY id""") if "work_runs" in tables else []
    raw_steps = collect("""SELECT id,owner,run_id,kind,label,status,evidence,created FROM work_steps
        WHERE run_id IN (SELECT id FROM work_runs WHERE chat_id=?) ORDER BY id""") if runs else []
    steps = [row[1:] for row in raw_steps]
    indexed = {(row[2], row[0]): i for i,row in enumerate(raw_steps)}
    plans = []
    if runs:
        for plan in collect("""SELECT owner,run_id,revision,goal,items,history,updated,project FROM work_plans
                WHERE run_id IN (SELECT id FROM work_runs WHERE chat_id=?) ORDER BY run_id"""):
            if plan[-1] != chat["project"]:
                raise ChatError("A task plan belongs to an earlier project. Move an independent branch instead.")
            plans.append(_plan(plan[:-1], indexed))
    if any(row[0] != owner for group in (docs, images, runs, steps, plans) for row in group):
        raise ChatError("The linked data belongs to another account.")
    if any(row[2] == "running" or row[6] or row[7] for row in runs):
        raise ChatError("This chat has active work or a linked runtime. Move an independent branch instead.")
    return {"title": chat["title"], "messages": messages, "documents": docs, "revisions": revisions,
            "images": images, "runs": runs, "steps": steps, "plans": plans}


def _fingerprint(snapshot):
    digest = hashlib.sha256()
    for name, value in snapshot.items():
        digest.update(name.encode())
        for row in [(value,)] if isinstance(value, str) else value:
            for item in row:
                raw = item if isinstance(item, bytes) else str(item).encode()
                digest.update(type(item).__name__.encode() + len(raw).to_bytes(8, "big") + raw)
    return digest.digest()


def review(store, owner, chat_id, operation):
    with store.lock:
        snapshot = _read(store, owner, chat_id)
    if operation == "lock":
        title = "Move to private chats and lock?"
        notice = ("Move this chat from ordinary history to the encrypted vault and lock the vault. "
                  "Other branches, prior exports, sync copies, existing memories and backups stay as they are. "
                  "This cannot erase every previous copy. Generated images remain stored until you move back.")
    else:
        title = "Save temporary chat?" if operation == "save" else "Move out of private chats?"
        notice = ("Move this chat into regular, searchable history. It may be stored without encryption, "
                  "used by recall or synced according to your settings. "
                  "The chat will leave its current location.")
    label = "".join(" " if unicodedata.category(c).startswith("C") else c for c in snapshot["title"])
    def count(n, singular):
        return f"{n} {singular}" if n == 1 else f"{n} {singular}s"

    counts = ", ".join(count(len(snapshot[key]), label) for key, label in (
        ("messages", "message"), ("documents", "document"), ("images", "generated image"),
        ("runs", "activity record"))) + ". Attachments move with their messages."
    message = (notice + "\n\n" + counts + "\nThe destination has no project, pin or links to other versions. "
               "Only saved content moves.\n\nConversation\n" + label[:160])
    return title, message, _fingerprint(snapshot)


def _write(target, owner, data):
    db = target.db
    new = target._new_chat_id()
    db.execute("INSERT INTO chats(id,owner,title,updated) VALUES(?,?,?,?)", (new, owner, data["title"], time.time()))
    for role, body, status, files in data["messages"]:
        mid = db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                         (new, role, body, status)).lastrowid
        if files is not None:
            db.execute("INSERT INTO message_files VALUES(?,?)", (mid, files))
    count = db.execute("SELECT count(*) FROM draft_documents WHERE owner=?", (owner,)).fetchone()[0]
    if count + len(data["documents"]) > 200:
        raise ChatError("This move would exceed the destination's 200-document limit.")
    for account, did, *rest in data["documents"]:
        db.execute("INSERT INTO draft_documents VALUES(?,?,?,?,?,?,?,?)", (did, account, new, *rest))
    db.executemany("INSERT INTO draft_revisions VALUES(?,?,?,?,?)", data["revisions"])
    if data["images"]:
        db.execute("""CREATE TABLE IF NOT EXISTS generated_images(
            id TEXT PRIMARY KEY,owner TEXT NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
            prompt TEXT NOT NULL,model TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL)""")
        for account, ident, *rest in data["images"]:
            db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)", (ident, account, new, *rest))
    for account, rid, status, started, updated, checkpoint, _, _ in data["runs"]:
        db.execute("""INSERT INTO work_runs(id,owner,chat_id,status,started,updated,checkpoint)
                      VALUES(?,?,?,?,?,?,?)""", (rid, account, new, status, started, updated, checkpoint))
    rebound = {}
    for index, step in enumerate(data["steps"]):
        cursor = db.execute("""INSERT INTO work_steps(owner,run_id,kind,label,status,evidence,created)
                               VALUES(?,?,?,?,?,?,?)""", step)
        rebound[(step[1], index)] = cursor.lastrowid
    for plan in data["plans"]:
        db.execute("""INSERT INTO work_plans(owner,run_id,revision,goal,items,history,updated,project)
                      VALUES(?,?,?,?,?,?,?,'')""", _plan(plan, rebound))
    return new


def move(source, target, owner, chat_id, expected, current):
    """An interruption can leave both copies, but never remove the only one."""
    if source is target:
        raise ChatError("Choose another storage location.")
    copied = False
    try:
        with source.lock, target.lock:
            if source.db.in_transaction or target.db.in_transaction:
                raise ChatError("The conversation store is busy. Try again in a moment.")
            with source.db:
                source.db.execute("BEGIN IMMEDIATE")
                snapshot = _read(source, owner, chat_id)
                if _fingerprint(snapshot) != expected or not current():
                    raise ChatError("The conversation or account changed. Review the move again.")
                with target.db:
                    new = _write(target, owner, snapshot)
                    if not current() or _read(target, owner, new) != snapshot:
                        raise ChatError("The destination could not be verified. The original is unchanged.")
                copied = True
                if not current():
                    raise ChatError("The session expired during the move.")
                if getattr(target, "is_private", False):
                    _mask_synced_chat(source.db, owner, chat_id)
                if source.db.execute("DELETE FROM chats WHERE id=? AND owner=?", (chat_id, owner)).rowcount != 1:
                    raise ChatError("The source changed during the move.")
                if not current():
                    raise ChatError("The session expired during the move.")
            return new
    except (sqlite3.Error, ChatError, VaultError) as error:
        if copied:
            raise ChatError("The destination was saved but the original may remain. Check both locations "
                            "before trying again. Locking is not confirmed.") from error
        if isinstance(error, ChatError):
            raise
        raise ChatError("The move could not be confirmed. The original remains. Check both locations "
                        "before trying again.") from error
