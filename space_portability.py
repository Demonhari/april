"""Portable Space history inside the existing encrypted project transaction.

Only validated data is transferred. Missing source links remain unavailable
snapshots; no provider reads, permission grants or source refreshes occur.
"""
import hashlib
import json
import re
import time

from chat import ChatError
from space_workspace import MAX_ITEMS, MAX_REVISIONS, MAX_STORAGE, digest, encoded, validate_content


def unavailable(ident):
    if re.fullmatch(r"unavailable-[0-9a-f]{64}", ident):
        return ident
    return "unavailable-" + hashlib.sha256(ident.encode("utf-8")).hexdigest()


def validate_space(items, chat_ids, doc_ids, file_ids):
    from project_sync import SyncError, _identifier, _text
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise SyncError("Invalid portable Space item count.")
    ids = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {"id", "chat_id", "kind", "history"}:
            raise SyncError("Invalid portable Space item.")
        ident = _identifier(item["id"])
        if ident in ids or ident.startswith("unavailable-"):
            raise SyncError("Duplicate or reserved Space identifier.")
        ids.add(ident)
        if item["chat_id"] is not None and _identifier(item["chat_id"]) not in chat_ids:
            raise SyncError("Space provenance is outside this portable project.")
        if not isinstance(item["history"], list) or not 1 <= len(item["history"]) <= MAX_REVISIONS:
            raise SyncError("Invalid portable Space revision history.")
    scopes = {"item": ids, "draft": doc_ids, "file": file_ids}
    for item in items:
        for revision in item["history"]:
            if not isinstance(revision, dict) or set(revision) != {"title", "content", "references"}:
                raise SyncError("Invalid portable Space revision.")
            title = _text(revision["title"], 180)
            if title != title.strip():
                raise SyncError("Invalid portable Space title.")
            refs = revision["references"]
            if not isinstance(refs, list) or len(refs) > 20:
                raise SyncError("Invalid portable Space source count.")
            seen = set()
            for ref in refs:
                if not isinstance(ref, dict) or set(ref) != {"kind", "id", "title", "revision", "digest"}:
                    raise SyncError("Invalid portable Space source snapshot.")
                kind = ref["kind"]
                if not isinstance(kind, str) or kind not in scopes:
                    raise SyncError("Invalid Space source kind.")
                ident = _identifier(ref["id"])
                if ((ident not in scopes[kind] and not re.fullmatch(r"unavailable-[0-9a-f]{64}", ident))
                        or (kind, ident) in seen or (kind == "item" and ident == item["id"])):
                    raise SyncError("Space source is outside this portable project.")
                seen.add((kind, ident))
                _text(ref["title"], 1000)
                n = ref["revision"]
                if (kind == "file" and n is not None) or (kind != "file" and (type(n) is not int or not 1 <= n <= 200)):
                    raise SyncError("Invalid Space source revision.")
                if not isinstance(ref["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", ref["digest"]):
                    raise SyncError("Invalid Space source digest.")
            try:
                revision["content"] = validate_content(item["kind"], title, revision["content"])
                digest({"kind": item["kind"], "title": title, "content": revision["content"], "references": refs})
            except ChatError as exc:
                raise SyncError("Invalid portable Space content: " + str(exc)) from None
    return items


def mapped_references(refs, maps):
    return [{**ref, "id": maps[ref["kind"]].get(ref["id"], unavailable(ref["id"]))}
            for ref in refs]


def snapshot(store, row, maps, chat_ids, global_id):
    from project_sync import SyncError
    history = []
    revisions = store.db.execute(
        "SELECT revision,title,payload,refs,digest FROM space_revisions WHERE item_id=? ORDER BY revision",
        (row["id"],)).fetchall()
    if len(revisions) != row["revision"] or not revisions or [v["revision"] for v in revisions] != list(range(1, row["revision"]+1)):
        raise SyncError("Space history is incomplete. No project snapshot was published.")
    last = revisions[-1]
    if any(last[key] != row[key] for key in ("title", "payload", "refs", "digest")):
        raise SyncError("Space current revision does not match its saved history.")
    for revision in revisions:
        history.append({"title": revision["title"], "content": json.loads(revision["payload"]),
                        "references": mapped_references(json.loads(revision["refs"]), maps)})
    return {"id": global_id, "chat_id": chat_ids.get(row["chat_id"]), "kind": row["kind"], "history": history}


def project_maps(store, owner, project):
    from project_sync import _global_id
    queries = {
        "item": ("space", "SELECT id FROM space_items WHERE owner=? AND project=?", (owner, project)),
        "draft": ("document", "SELECT d.id FROM draft_documents d JOIN chats c ON c.id=d.chat_id WHERE d.owner=? AND c.owner=? AND c.project=?", (owner, owner, project)),
        "file": ("file", "SELECT f.id FROM library_files f JOIN project_file_links p ON p.file_id=f.id AND p.owner=f.owner WHERE f.owner=? AND p.project=?", (owner, project)),
        "chat": ("chat", "SELECT id FROM chats WHERE owner=? AND project=?", (owner, project)),
    }
    return {kind: {row[0]: _global_id(store, owner, category, row[0])
                   for row in store.db.execute(query, args)}
            for kind, (category, query, args) in queries.items()}


def export_space(store, owner, project, add):
    maps = project_maps(store, owner, project)
    for row in store.db.execute("SELECT * FROM space_items WHERE owner=? AND project=? ORDER BY id", (owner, project)):
        add("space", snapshot(store, row, maps, maps["chat"], maps["item"][row["id"]]))


def import_space(store, owner, project, items, chats, documents, files, result, as_shared):
    from project_sync import SyncError, _hash, _lookup, _new_id, _register, _remember, _seen
    if not items:
        return
    canonical = project_maps(store, owner, project)
    destinations = {}
    plans = []
    count = store.db.execute("SELECT count(*) FROM space_items WHERE owner=?", (owner,)).fetchone()[0]
    used = store.db.execute("""SELECT coalesce(sum(length(r.payload)+length(r.refs)),0)
        FROM space_revisions r JOIN space_items s ON s.id=r.item_id WHERE s.owner=?""", (owner,)).fetchone()[0]
    for remote in items:
        ident = remote["id"]
        fingerprint = _hash(remote)
        prior = None if as_shared else _seen(store, owner, project, "space", ident, fingerprint)
        if prior:
            destinations[ident] = prior
            continue
        local = None if as_shared else _lookup(store, owner, "space", ident)
        current = store.db.execute("SELECT * FROM space_items WHERE owner=? AND id=?", (owner, local)).fetchone() if local else None
        conflict = False
        chat_id = chats.get(remote["chat_id"])
        offset = 0
        if current:
            if current["project"] != project or current["kind"] != remote["kind"] or current["chat_id"] != chat_id:
                conflict = True
            else:
                previous = snapshot(store, current, canonical, canonical["chat"], ident)["history"]
                incoming = remote["history"]
                if incoming[:len(previous)] == previous:
                    offset = len(previous)
                elif previous[:len(incoming)] == incoming:
                    offset = len(incoming)
                else:
                    conflict = True
            if conflict:
                local = None
        if not local:
            if count >= MAX_ITEMS:
                raise SyncError("Import would exceed the 200-item Space account limit.")
            count += 1
            local = _new_id(store, "space_items", ident if not as_shared and not conflict else None)
            # Reserve this ID before another incoming item can choose it.
            # New rows have their first revision written below, in the same
            # transaction; no partially populated row can be committed.
            now = time.time()
            store.db.execute("INSERT INTO space_items VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                             (local, owner, chat_id, project, remote["kind"], remote["history"][-1]["title"],
                              0, "{}", "[]", "", now, now))
            _register(store, owner, "space", local if as_shared or conflict else ident, local)
            result["space_added"] += 1
            if conflict:
                result["conflicts"].append({"kind": "space", "title": remote["history"][-1]["title"], "copy_id": local})
        elif offset < len(remote["history"]):
            result["space_updated"] += 1
        destinations[ident] = local
        plans.append((remote, local, offset, fingerprint))
    maps = {"item": destinations, "draft": documents, "file": files}
    for remote, local, offset, fingerprint in plans:
        for n, revision in enumerate(remote["history"][offset:], offset+1):
            refs = mapped_references(revision["references"], maps)
            payload, refs_json = encoded(revision["content"]), encoded(refs)
            used += len(payload) + len(refs_json)
            if used > MAX_STORAGE:
                raise SyncError("Import would exceed the 64 MiB Space account limit.")
            try:
                value = digest({"kind": remote["kind"], "title": revision["title"], "content": revision["content"], "references": refs})
            except ChatError as exc:
                raise SyncError("Imported Space revision exceeds its content limit.") from exc
            now = time.time()
            store.db.execute("INSERT INTO space_revisions VALUES(?,?,?,?,?,?,?)",
                             (local, n, revision["title"], payload, refs_json, value, now))
            store.db.execute("UPDATE space_items SET title=?,revision=?,payload=?,refs=?,digest=?,updated=? WHERE owner=? AND id=?",
                             (revision["title"], n, payload, refs_json, value, now, owner, local))
        if not as_shared:
            _remember(store, owner, project, "space", remote["id"], fingerprint, local)
