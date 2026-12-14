"""Message edition links live inside the owning store. No text is duplicated."""
import uuid


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS message_editions(
        message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        family TEXT NOT NULL, edition INTEGER NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS messages_by_chat ON messages(chat_id,id)")
    db.execute("CREATE INDEX IF NOT EXISTS edition_family ON message_editions(family,edition,message_id)")


def link(db, source, target, *, edited):
    """Forked prefixes retain a single edition. Only an edit makes a new one."""
    meta = db.execute("SELECT family,edition FROM message_editions WHERE message_id=?", (source,)).fetchone()
    if meta:
        family, edition = meta
    else:
        family, edition = uuid.uuid4().hex, 1
        db.execute("INSERT INTO message_editions VALUES(?,?,?)", (source, family, edition))
    if edited:
        edition = db.execute("SELECT MAX(edition)+1 FROM message_editions WHERE family=?", (family,)).fetchone()[0]
    db.execute("INSERT INTO message_editions VALUES(?,?,?)", (target, family, edition))


def neighbors(db, owner, chat_id):
    """Pick the earliest remaining branch per edition within this project only."""
    rows = db.execute("""
        SELECT original.id AS anchor, active.edition, other.edition, candidate.chat_id
        FROM messages original
        JOIN chats current_chat ON original.chat_id=current_chat.id
        JOIN message_editions active ON active.message_id=original.id
        JOIN message_editions other ON other.family=active.family
        JOIN messages candidate ON candidate.id=other.message_id
        JOIN chats sibling ON sibling.id=candidate.chat_id
        WHERE original.chat_id=? AND current_chat.owner=? AND sibling.owner=?
            AND current_chat.project=sibling.project AND sibling.archived=0
        ORDER BY original.id,other.edition,candidate.id
    """, (chat_id, owner, owner))
    by_message = {}
    for anchor, current, version, branch in rows:
        by_message.setdefault((anchor, current), {}).setdefault(version, branch)
    result = {}
    for (anchor, current), variants in by_message.items():
        if len(variants) > 1 and current in variants:
            ordered = list(variants)
            index = ordered.index(current)
            result[anchor] = {
                "index": index + 1, "total": len(variants),
                "previous": variants[ordered[index-1]] if index else None,
                "next": variants[ordered[index+1]] if index+1 < len(variants) else None,
            }
    return result
