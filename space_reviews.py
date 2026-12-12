"""Local revision-bound discussions and bounded comparisons for Space."""
from difflib import unified_diff
import hashlib
import json
import time
import uuid

from chat import ChatError


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS space_reviews(
        id TEXT PRIMARY KEY, item_id TEXT NOT NULL REFERENCES space_items(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, digest TEXT NOT NULL, messages TEXT NOT NULL,
        version INTEGER NOT NULL, resolved INTEGER NOT NULL, updated REAL NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS space_reviews_by_item ON space_reviews(item_id,updated)")


def _revision(space, owner, ident, revision):
    current = space._row(owner, ident)
    if type(revision) is not int or current["revision"] != revision:
        raise ChatError("This saved version changed. Reopen the item before reviewing.")
    return current


def threads(space, owner, ident, revision, update=None):
    """Replies and resolution require both a fresh item and a fresh discussion."""
    with space.store.lock, space.store.db as db:
        current = _revision(space, owner, ident, revision)
        if update is not None:
            if not isinstance(update, dict):
                raise ChatError("Choose a note, reply or resolution.")
            new = set(update) == {"text"}
            if not new and set(update) not in ({"id", "version", "text"}, {"id", "version", "resolved"}):
                raise ChatError("Use a single review action.")
            message = update.get("text")
            if "text" in update and (not isinstance(message, str) or not message.strip()
                    or len(message) > 1500 or any(0xd800 <= ord(c) <= 0xdfff or c == "\x00" for c in message)):
                raise ChatError("Use 1–1,500 characters of review text.")
            stamp = time.time()
            if new:
                if db.execute("SELECT count(*) FROM space_reviews WHERE item_id=?", (ident,)).fetchone()[0] >= 60:
                    raise ChatError("This item has reached its limit of 60 discussions.")
                db.execute("INSERT INTO space_reviews VALUES(?,?,?,?,?,1,0,?)",
                    (uuid.uuid4().hex, ident, revision, current["digest"],
                     json.dumps([{"text": message.strip(), "revision": revision, "created": stamp}]), stamp))
            else:
                if not isinstance(update["id"], str) or type(update["version"]) is not int:
                    raise ChatError("Choose a saved discussion.")
                prior = db.execute("SELECT * FROM space_reviews WHERE id=? AND item_id=? AND version=?",
                    (update["id"], ident, update["version"])).fetchone()
                if not prior:
                    raise ChatError("This discussion changed. Reload the notes before responding.")
                messages = json.loads(prior["messages"])
                resolved = update.get("resolved", bool(prior["resolved"]))
                if type(resolved) is not bool:
                    raise ChatError("Choose resolve or reopen.")
                if message is not None:
                    if resolved or len(messages) >= 12:
                        raise ChatError("Reply to an open discussion with fewer than twelve messages.")
                    messages.append({"text": message.strip(), "revision": revision, "created": stamp})
                changed = db.execute("""UPDATE space_reviews SET messages=?,resolved=?,updated=?,version=version+1
                    WHERE item_id=? AND id=? AND version=?""",
                    (json.dumps(messages), int(resolved), stamp, ident, update["id"], update["version"]))
                if not changed.rowcount:
                    raise ChatError("This discussion changed. Reload the notes before responding.")
        return [{"id": row["id"], "version": row["version"], "revision": row["revision"],
                 "matches_current": row["digest"] == current["digest"], "resolved": bool(row["resolved"]),
                 "messages": json.loads(row["messages"])} for row in db.execute(
                     "SELECT * FROM space_reviews WHERE item_id=? ORDER BY resolved,updated DESC LIMIT 60", (ident,))]


def _lines(row):
    data = json.loads(row["payload"])
    # Never dump embedded images in the revision viewer.
    for asset in data.pop("assets", []):
        yield "Image " + hashlib.sha256(asset.encode()).hexdigest()
    yield "Title " + row["title"]
    if set(data) == {"body"}:
        yield from data["body"].splitlines()
    else:
        yield from json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True).splitlines()
    for source in json.loads(row["refs"]):
        yield "Linked source " + json.dumps(source, ensure_ascii=False, sort_keys=True)


def compare(space, owner, ident, revision, previous):
    with space.store.lock:
        current = _revision(space, owner, ident, revision)
        if type(previous) is not int or not 1 <= previous <= revision:
            raise ChatError("Choose an existing saved version.")
        old = space.store.db.execute("SELECT * FROM space_revisions WHERE item_id=? AND revision=?",
                                     (ident, previous)).fetchone()
        if old is None:
            raise ChatError("The earlier version is unavailable.")
    from itertools import islice
    left, right = [list(islice(_lines(item), 5001)) for item in (old, current)]
    limited = max(len(left), len(right)) > 5000
    output, used = [], 0
    for line in unified_diff(left[:5000], right[:5000], "Revision " + str(previous),
                             "Revision " + str(revision), n=2, lineterm=""):
        if used + len(line) + 1 > 24000:
            output.append(line[:24000-used])
            limited = True
            break
        output.append(line)
        used += len(line) + 1
    return {"same": old["digest"] == current["digest"], "limited": limited,
            "diff": "\n".join(output), "previous": previous, "current": revision}
