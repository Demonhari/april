"""Optional local Space drafts derived from already-authorized schedule results.

Only store a receipt for the saved message. Never make a second copy of a
private source, start a request, edit a saved revision or publish a change.
"""
import hashlib
import json
import time
import uuid
from copy import deepcopy

from chat import ChatError, MARKDOWN
from space_workspace import digest, validate_content


def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS space_updates(
        item TEXT PRIMARY KEY REFERENCES space_items(id) ON DELETE CASCADE,
        owner TEXT NOT NULL, revision INTEGER NOT NULL, target TEXT NOT NULL,
        schedule TEXT NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
        scope TEXT NOT NULL, grant_id TEXT NOT NULL, remaining INTEGER NOT NULL,
        message INTEGER REFERENCES messages(id) ON DELETE SET NULL,
        result_digest TEXT, updated REAL, status TEXT NOT NULL, last_run REAL)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS space_updates_stop
        AFTER UPDATE OF revision ON space_items WHEN NEW.revision<>OLD.revision
        BEGIN DELETE FROM space_updates WHERE item=OLD.id; END""")


def _ordinary(db, owner, schedule):
    for table in ("responsibility_monitors", "daily_briefing_schedules", "memory_profile_schedules"):
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                and db.execute(f"SELECT 1 FROM {table} WHERE owner=? AND schedule_id=?",
                               (owner, schedule)).fetchone()):
            return False
    return True


def _scope(bridge, row):
    identity = {}
    for provider in json.loads(row["providers"]):
        record = bridge.connections.get(row["owner"], provider)
        if not record or not record.get("connection_id"):
            raise ChatError("Reconnect the scheduled apps before linking an update.")
        identity[provider] = record["connection_id"]
    return digest({"accounts": identity, "schedule": {k:row[k] for k in
                   ("owner","id","title","prompt","model","web","interval_seconds","notify_mode","match_text")}})


def _targets(row):
    data = row["content"]
    if data.get("assets") or "blocks" in data:
        raise ChatError("Use a Markdown page, workbook or deck without embedded images.")
    if row["kind"] == "page":
        return {"append": "Append report", "replace": "Replace page text"}
    if row["kind"] == "workbook":
        return {"sheet": "Add a report worksheet", "artifact": "Replace workbook from one XLSX artifact"}
    targets = {str(i): f"Replace notes on slide {i+1} · {s['title']}"
               for i,s in enumerate(data["slides"])}
    return {**targets,"artifact": "Replace deck from one PPTX artifact"}


def _artifact(row, text):
    """Accept the same explicit Office block as the response editor. No image lookup."""
    from plugin_packages import _unique_object
    try:
        blocks = [t.content for t in MARKDOWN.parse(text)
                  if t.type=="fence" and t.info.strip().lower()=="april-artifact"]
        if len(blocks)!=1:
            raise ValueError()
        data = json.loads(blocks[0],object_pairs_hook=_unique_object)
        expected = "xlsx" if row["kind"]=="workbook" else "pptx"
        if not isinstance(data,dict) or "assets" in data or data.get("format")!=expected:
            raise ValueError()
        return validate_content(row["kind"],row["title"],data)
    except (ValueError,TypeError,KeyError,RecursionError,ChatError):
        raise ChatError("Use one valid APRIL artifact matching this item without images.") from None


def draft(row, target, text):
    """Treat reports as literal data, including any formula-like strings."""
    if target not in _targets(row) or not text.strip() or len(text) > 24000:
        raise ChatError("Use a nonempty report of up to 24,000 characters.")
    if target == "artifact":
        return _artifact(row,text)
    data = deepcopy(row["content"])
    if row["kind"] == "page":
        data["body"] = (data["body"]+"\n\n" if target == "append" else "") + text
    elif row["kind"] == "workbook":
        from space_editing import _workbook
        data = _workbook(data)
        used = {s["name"].casefold() for s in data["sheets"]}
        name = next(f"Report {i}" for i in range(1,32) if f"report {i}" not in used)
        lines = [line[i:i+500] for line in text.splitlines() for i in range(0,max(1,len(line)),500)]
        data["sheets"].append({"name":name, "rows":[["Scheduled report"]]+[[line] for line in lines]})
    else:
        data["slides"][int(target)]["notes"] = text
    return validate_content(row["kind"],row["title"],data)


def _fingerprint(chat, body):
    return hashlib.sha256((chat+"\0"+body).encode()).hexdigest()


def capture(bridge, owner, schedule, chat, mid):
    """Run only after final persistence of a completed schedule and message."""
    store = bridge.store
    with bridge.guard, store.lock, store.db:
        db = store.db
        if (bridge.owner != owner or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='space_updates'").fetchone()):
            return
        rules = db.execute("""SELECT * FROM space_updates WHERE owner=? AND schedule=?
                              AND remaining>0 AND message IS NOT ?""",(owner,schedule,mid)).fetchall()
        if not rules:
            return
        job = db.execute("""SELECT * FROM schedules WHERE owner=? AND id=? AND chat_id=?
                     AND state IN ('queued','complete') AND last_error=''""",(owner,schedule,chat)).fetchone()
        message = db.execute("""SELECT m.body FROM messages m JOIN chats c ON c.id=m.chat_id
                     WHERE c.owner=? AND m.chat_id=? AND m.id=? AND m.role='assistant'
                     AND m.status='complete' AND c.archived=0 AND c.project=''""",(owner,chat,mid)).fetchone()
        if not job or not message or not _ordinary(db,owner,schedule):
            return
        body = message["body"]
        try:
            scope = _scope(bridge,job)
        except Exception:
            scope = None
        for rule in rules:
            # A new review after schedule completion must never import that
            # earlier run, even if completion handling is still unwinding.
            if job["last_run"] is None or (rule["last_run"] is not None and job["last_run"] <= rule["last_run"]):
                continue
            if rule["scope"] != scope:
                db.execute("""UPDATE space_updates SET status='review', remaining=0,
                           message=NULL, result_digest=NULL WHERE grant_id=?""",(rule["grant_id"],))
                continue
            item = bridge.space_workspace.get(owner,rule["item"])
            if item["revision"] != rule["revision"]:
                continue
            try:
                draft(item, rule["target"], body)
                status = "ready"
            except ChatError:
                status = "invalid"
            db.execute("""UPDATE space_updates SET message=?, result_digest=?, updated=?,
                       remaining=remaining-1, status=?, last_run=? WHERE grant_id=? AND remaining>0""",
                       (mid,_fingerprint(chat,body),time.time(),status,job["last_run"],rule["grant_id"]))


def manage(bridge, chat, ident, revision, action):
    """Native review binds the destination, source schedule and app identities."""
    owner, store = bridge._require(), bridge.store
    db = store.db
    space = bridge.space_workspace

    def current():
        if (bridge._require()!=owner or not isinstance(chat,str) or bridge._chat_store(owner,chat) is not store
                or store._require(owner,chat)["archived"]):
            raise ChatError("Choose an active, saved conversation.")
        item = space.get(owner,ident)
        space._context(owner,item,chat)
        if type(revision) is not int or item["revision"] != revision:
            raise ChatError("The item changed. Reopen its latest revision.")
        return item

    def rule():
        return db.execute("SELECT * FROM space_updates WHERE owner=? AND item=?",(owner,ident)).fetchone()

    def source(key):
        job = db.execute("SELECT * FROM schedules WHERE owner=? AND id=?",(owner,key)).fetchone()
        if not job or not _ordinary(db,owner,key):
            raise ChatError("Choose a regular schedule for this account.")
        return job

    def describe():
        binding = rule()
        jobs = [{"id":r["id"],"title":r["title"]} for r in db.execute(
                "SELECT id,title FROM schedules WHERE owner=? AND enabled=1 AND state='queued' ORDER BY next_due",
                (owner,)) if _ordinary(db,owner,r["id"])]
        summary = None
        if binding:
            summary = {k:binding[k] for k in ("target","remaining","updated","status","grant_id")}
            summary["title"] = source(binding["schedule"])["title"]
            if summary["status"]=="ready" and binding["message"] is None:
                summary["status"]="removed"
        return {"jobs":jobs, "targets":targets, "binding":summary}

    with store.lock, db:
        item = current()
        targets = _targets(item)
        _setup(db)
        if action is None:
            return describe()
        if not isinstance(action,dict):
            raise ChatError("Choose a scheduled update.")
        action = dict(action)
        old = rule()
        if action.get("grant_id") != (old["grant_id"] if old else None):
            raise ChatError("The link changed. Refresh updates.")
        if old and set(action)=={"grant_id","action"}:
            if action["action"]=="remove":
                db.execute("DELETE FROM space_updates WHERE owner=? AND item=?",(owner,ident))
                return describe()
            if action["action"]=="draft" and old["status"]=="ready":
                message = db.execute("""SELECT m.body,m.chat_id FROM messages m JOIN chats c ON c.id=m.chat_id
                     WHERE m.id=? AND c.owner=? AND c.archived=0 AND c.project=''
                     AND m.role='assistant' AND m.status='complete'""",(old["message"],owner)).fetchone()
                if (not message or _fingerprint(message["chat_id"],message["body"]) != old["result_digest"]
                        or old["scope"] != _scope(bridge,source(old["schedule"]))):
                    raise ChatError("The scheduled result or app connection changed. Review a new link.")
                return {"content":draft(item,old["target"],message["body"]), "updated":old["updated"]}
        if (set(action)!={"grant_id","action","target","schedule","limit"} or action["action"]!="bind"
                or not isinstance(action["target"],str) or action["target"] not in targets
                or not isinstance(action["schedule"],str) or type(action["limit"]) is not int
                or not 1 <= action["limit"] <= 20):
            raise ChatError("Choose a schedule, destination and 1–20 results.")
        job = source(action["schedule"])
        if not job["enabled"] or job["state"]!="queued":
            raise ChatError("Select an enabled schedule between runs.")
        scope = _scope(bridge,job)
    if not bridge._confirm_native("Prepare local Space updates?",
            f"{item['title']} · revision {revision} · {item['project'] or 'Personal Space'}\n"
            f"{targets[action['target']]}\n\nSchedule · {job['title']}\n{job['prompt']}\n"
            f"Model · {job['model']}\nRead-only apps · {', '.join(json.loads(job['providers'])) or 'none'}"
            f"\nWeb search · {'on' if job['web'] else 'off'}\n\n"
            f"Link the next {action['limit']} completed reports from this schedule. Only the latest draft is offered. "
            "Reports can contain private data. Saving a new revision disconnects the link. "
            "This replaces any earlier link. No extra requests, automatic saves or publication."):
        return False
    with store.lock, db:
        current()
        present = rule()
        if ((dict(present) if present else None) != (dict(old) if old else None)
                or dict(source(job["id"])) != dict(job) or scope != _scope(bridge,job)):
            raise ChatError("The schedule, link or app account changed during review.")
        db.execute("""INSERT OR REPLACE INTO space_updates
            (item,owner,revision,target,schedule,scope,grant_id,remaining,status,last_run)
            VALUES(?,?,?,?,?,?,?,?,'waiting',?)""",(ident,owner,revision,action["target"],job["id"],
                                                   scope,uuid.uuid4().hex,action["limit"],job["last_run"]))
        return describe()
