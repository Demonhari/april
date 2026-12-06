"""Bounded account-scoped completion receipts, separate from task execution."""
import time
import uuid

from chat import ChatError


SOURCES = frozenset({"chat", "work", "code", "research", "schedule", "remote"})
STATUSES = frozenset({"complete", "awaiting_review", "awaiting_approval", "paused", "stopped", "failed", "blocked"})
DEFAULTS = {"desktop": False, "include_chat": False}
MAX_RECORDS = 300


class CompletionInbox:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        with store.lock, store.db:
            store.db.executescript("""
                CREATE TABLE IF NOT EXISTS completion_preferences(
                    owner TEXT PRIMARY KEY, desktop INTEGER NOT NULL DEFAULT 0,
                    include_chat INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS completion_notifications(
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, event_key TEXT NOT NULL,
                    source TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE,
                    UNIQUE(owner,event_key));
                CREATE INDEX IF NOT EXISTS completions_owner ON completion_notifications(owner,created);
            """)

    def preferences(self, owner):
        with self.store.lock:
            row = self.store.db.execute("SELECT desktop,include_chat FROM completion_preferences WHERE owner=?", (owner,)).fetchone()
        return {key: bool(row[key]) for key in DEFAULTS} if row else dict(DEFAULTS)

    def configure(self, owner, settings):
        if not isinstance(owner, str) or not owner:
            raise ChatError("Continue with ChatGPT to configure notifications.")
        if not isinstance(settings, dict) or set(settings) != set(DEFAULTS) or any(type(value) is not bool for value in settings.values()):
            raise ChatError("Choose the completion inbox and desktop notification preferences.")
        with self.store.lock, self.store.db:
            self.store.db.execute("""INSERT INTO completion_preferences VALUES(?,?,?) ON CONFLICT(owner)
                DO UPDATE SET desktop=excluded.desktop,include_chat=excluded.include_chat""",
                (owner, int(settings["desktop"]), int(settings["include_chat"])))
        return self.preferences(owner)

    def record(self, owner, event_key, source, status, chat_id=None):
        if (not isinstance(owner, str) or not owner or not isinstance(event_key, str) or not 1 <= len(event_key) <= 240
                or not isinstance(source, str) or source not in SOURCES or not isinstance(status, str) or status not in STATUSES):
            raise ChatError("Invalid completion receipt.")
        with self.store.lock, self.store.db:
            if chat_id is not None:
                self.store._require(owner, chat_id)
            result = self.store.db.execute("""INSERT OR IGNORE INTO completion_notifications
                (id,owner,event_key,source,status,created,chat_id) VALUES(?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, owner, event_key, source, status, self.clock(), chat_id))
            self.store.db.execute("""DELETE FROM completion_notifications WHERE owner=? AND id NOT IN
                (SELECT id FROM completion_notifications WHERE owner=? ORDER BY created DESC,rowid DESC LIMIT ?)""",
                (owner, owner, MAX_RECORDS))
            return result.rowcount == 1

    def state(self, owner, include_read=False):
        if type(include_read) is not bool:
            raise ChatError("Choose whether to include read notifications.")
        if not owner:
            return {"items": [], "unread": 0, "preferences": dict(DEFAULTS)}
        with self.store.lock:
            rows = self.store.db.execute("""SELECT n.id,n.source,n.status,n.created,n.is_read,n.chat_id,c.title
                FROM completion_notifications n LEFT JOIN chats c ON c.id=n.chat_id AND c.owner=n.owner
                WHERE n.owner=? AND (? OR n.is_read=0) ORDER BY n.created DESC,n.rowid DESC LIMIT 100""",
                (owner, int(include_read))).fetchall()
            count = self.store.db.execute("SELECT count(*) FROM completion_notifications WHERE owner=? AND is_read=0", (owner,)).fetchone()[0]
        return {"items": [{**dict(row), "is_read": bool(row["is_read"])} for row in rows],
                "unread": count, "preferences": self.preferences(owner), "retained_limit": MAX_RECORDS,
                "display_limit": 100}

    def mark(self, owner, identifiers, read=True):
        if (not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100
                or any(not isinstance(ident, str) or len(ident) != 32 or any(c not in "0123456789abcdef" for c in ident) for ident in identifiers)
                or len(set(identifiers)) != len(identifiers) or type(read) is not bool):
            raise ChatError("Choose up to one hundred notifications from this account.")
        marks = ",".join("?" for _ in identifiers)
        with self.store.lock, self.store.db:
            count = self.store.db.execute("SELECT count(*) FROM completion_notifications WHERE owner=? AND id IN (" + marks + ")", (owner, *identifiers)).fetchone()[0]
            if count != len(identifiers):
                raise ChatError("A notification is no longer available for this account. Reload the inbox.")
            self.store.db.execute("UPDATE completion_notifications SET is_read=? WHERE owner=? AND id IN (" + marks + ")", (int(read), owner, *identifiers))
        return True

    def clear_read(self, owner):
        with self.store.lock, self.store.db:
            count = self.store.db.execute("DELETE FROM completion_notifications WHERE owner=? AND is_read=1", (owner,)).rowcount
        return {"removed": count}


def notify_completion():
    """Best-effort generic native delivery; never include account or task text."""
    import sys
    if sys.platform != "darwin":
        return False
    try:
        from Foundation import NSUserNotification, NSUserNotificationCenter
        notification = NSUserNotification.alloc().init()
        notification.setTitle_("APRIL")
        notification.setInformativeText_("A saved task has an update. Open APRIL's Inbox to review it.")
        NSUserNotificationCenter.defaultUserNotificationCenter().deliverNotification_(notification)
        return True
    except Exception:
        return False
