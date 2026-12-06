"""Bounded owner memory revision history; deletion removes saved snapshots."""
import time

from chat import ChatError

HISTORY_PER_MEMORY = 40


def initialize_history(store):
    """Capture database mutations atomically, including consolidation updates.

    Old versions never existed for pre-migration memories: their baseline is
    honestly labeled first_observed, not a reconstructed creation event.
    """
    with store.lock, store.db:
        store.db.executescript("""
            CREATE TABLE IF NOT EXISTS memory_events(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                owner TEXT NOT NULL, revision INTEGER NOT NULL, event TEXT NOT NULL,
                memory_key TEXT NOT NULL, content TEXT NOT NULL, category TEXT NOT NULL,
                state TEXT NOT NULL, scope_project TEXT NOT NULL, expires_at REAL,
                pinned INTEGER NOT NULL, source_chat TEXT REFERENCES chats(id) ON DELETE SET NULL,
                source_message INTEGER REFERENCES messages(id) ON DELETE SET NULL,
                source_quote TEXT NOT NULL, recorded REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS memory_events_owner ON memory_events(owner,id DESC);
            CREATE INDEX IF NOT EXISTS memory_events_record ON memory_events(memory_id,id DESC);
            CREATE TRIGGER IF NOT EXISTS memory_events_insert AFTER INSERT ON memories BEGIN
                INSERT INTO memory_events(memory_id,owner,revision,event,memory_key,content,category,state,scope_project,
                    expires_at,pinned,source_chat,source_message,source_quote,recorded)
                VALUES(NEW.id,NEW.owner,NEW.revision,CASE WHEN NEW.state='suggested' THEN 'suggested' ELSE 'created' END,
                    NEW.memory_key,NEW.content,NEW.category,NEW.state,NEW.scope_project,NEW.expires_at,NEW.pinned,
                    NEW.source_chat,NEW.source_message,NEW.source_quote,NEW.updated);
            END;
            CREATE TRIGGER IF NOT EXISTS memory_events_update AFTER UPDATE ON memories
            WHEN NEW.revision<>OLD.revision OR NEW.content<>OLD.content OR NEW.memory_key<>OLD.memory_key
                OR NEW.state<>OLD.state OR NEW.scope_project<>OLD.scope_project
                OR NEW.expires_at IS NOT OLD.expires_at OR NEW.pinned<>OLD.pinned
            BEGIN
                INSERT INTO memory_events(memory_id,owner,revision,event,memory_key,content,category,state,scope_project,
                    expires_at,pinned,source_chat,source_message,source_quote,recorded)
                VALUES(NEW.id,NEW.owner,NEW.revision,
                    CASE WHEN NEW.state='active' AND OLD.state='suggested' THEN 'approved'
                         WHEN NEW.state='active' AND OLD.state<>'active' THEN 'restored'
                         WHEN NEW.state='superseded' AND OLD.state<>'superseded' THEN 'superseded'
                         WHEN NEW.state='rejected' AND OLD.state<>'rejected' THEN 'rejected'
                         WHEN NEW.content<>OLD.content OR NEW.memory_key<>OLD.memory_key OR NEW.category<>OLD.category THEN 'edited'
                         WHEN NEW.scope_project<>OLD.scope_project OR NEW.expires_at IS NOT OLD.expires_at OR NEW.pinned<>OLD.pinned THEN 'scope_changed'
                         ELSE 'reviewed' END,
                    NEW.memory_key,NEW.content,NEW.category,NEW.state,NEW.scope_project,NEW.expires_at,NEW.pinned,
                    NEW.source_chat,NEW.source_message,NEW.source_quote,NEW.updated);
                DELETE FROM memory_events WHERE id IN
                    (SELECT id FROM memory_events WHERE memory_id=NEW.id ORDER BY id DESC LIMIT -1 OFFSET 40);
            END;
        """)
        store.db.execute("""INSERT INTO memory_events(memory_id,owner,revision,event,memory_key,content,category,state,
            scope_project,expires_at,pinned,source_chat,source_message,source_quote,recorded)
            SELECT m.id,m.owner,m.revision,'first_observed',m.memory_key,m.content,m.category,m.state,m.scope_project,
                m.expires_at,m.pinned,m.source_chat,m.source_message,m.source_quote,?
            FROM memories m WHERE NOT EXISTS(SELECT 1 FROM memory_events e WHERE e.memory_id=m.id)""", (time.time(),))


def memory_timeline(store, owner, ident=None, *, before=None, limit=60):
    if (not isinstance(owner, str) or not owner or ident is not None and
            (not isinstance(ident, str) or not ident or len(ident) > 80)):
        raise ChatError("Choose a memory from the current account.")
    if type(limit) is not int or not 1 <= limit <= 100 or before is not None and (type(before) is not int or before < 1):
        raise ChatError("Choose a bounded memory timeline page.")
    with store.lock:
        if ident is not None and not store.db.execute("SELECT 1 FROM memories WHERE owner=? AND id=?", (owner, ident)).fetchone():
            raise ChatError("Memory not found.")
        rows = store.db.execute("""SELECT e.*, current.revision AS current_revision,
            CASE WHEN c.owner=e.owner AND m.chat_id=c.id AND m.role='user' AND m.status='complete' THEN 1 ELSE 0 END AS source_available
            FROM memory_events e JOIN memories current ON current.id=e.memory_id AND current.owner=e.owner
            LEFT JOIN chats c ON c.id=e.source_chat
            LEFT JOIN messages m ON m.id=e.source_message
            WHERE e.owner=? AND (? IS NULL OR e.memory_id=?) AND (? IS NULL OR e.id<?)
            ORDER BY e.id DESC LIMIT ?""", (owner, ident, ident, before, before, limit + 1)).fetchall()
        total = store.db.execute("SELECT count(*) FROM memory_events WHERE owner=? AND (? IS NULL OR memory_id=?)", (owner, ident, ident)).fetchone()[0]
        events = []
        for row in rows[:limit]:
            event = dict(row)
            event.pop("owner")
            event["pinned"] = bool(event["pinned"])
            event["source_available"] = bool(event["source_available"])
            event["can_restore"] = event["state"] == "active" and event["revision"] != event["current_revision"] and (event["expires_at"] is None or event["expires_at"] > time.time())
            if not event["source_available"]:
                event["source_chat"] = event["source_message"] = None
            events.append(event)
        return {"events": events, "next_before": events[-1]["id"] if len(rows) > limit else None,
                "retained_events": total, "per_memory_limit": HISTORY_PER_MEMORY,
                "scope": "current account", "verified_fact": False,
                "history_note": "Up to 40 recorded revisions per memory. Earlier records begin when tracking was introduced. Deleting a memory removes its timeline."}


def restore_revision(store, owner, ident, event_id, expected_revision):
    if not isinstance(ident, str) or len(ident) > 80 or type(event_id) is not int or type(expected_revision) is not int:
        raise ChatError("Review a saved memory revision before restoring it.")
    with store.lock, store.db:
        row = store.db.execute("SELECT * FROM memory_events WHERE owner=? AND memory_id=? AND id=?", (owner, ident, event_id)).fetchone()
        if not row or row["state"] != "active":
            raise ChatError("Choose a previously approved memory revision.")
        if row["revision"] == expected_revision:
            raise ChatError("This is already the current memory revision.")
        # Existing save performs the current-revision, expiry, project, conflict
        # and wording checks. Restoring never silently supersedes another fact.
        return store.memory_save(owner, row["memory_key"], row["content"], row["category"], ident,
                                 expected_revision, False,
                                 {"scope_project": row["scope_project"], "expires_at": row["expires_at"], "pinned": bool(row["pinned"])})
