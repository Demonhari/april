"""Encrypted portable projects and opt-in synchronization through a chosen folder.

The folder's transport (for example iCloud Drive) belongs to the owner. APRIL
does not provision a cloud account or run a background service. Each local
installation publishes its own snapshot; differing histories become copies.
Only project content is portable, including its generated images and Space history. Credentials, account settings, temporary
chats, action approvals and execution permissions never enter the bundle.
"""
import base64
import hashlib
import json
import math
import os
import re
import stat
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt


from attachments import MAX_FILE_BYTES, MAX_REQUEST_BYTES, MAX_FILES as MAX_TURN_FILES, MAX_IMAGE_BYTES

MAGIC = b"APRIL-PROJECT\x00\x01"
MAX_BUNDLE = 48 * 1024 * 1024
MAX_CHATS = 200
MAX_MESSAGES = 5000
MAX_DOCUMENTS = 200
MAX_FILES = 100
MAX_IMAGES = 100
MAX_SNAPSHOTS = 32
MAX_FOLDER_BYTES = 128 * 1024 * 1024


class SyncError(RuntimeError):
    pass


class SyncConflict(SyncError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _project_hash(payload):
    return _hash({key: value for key, value in payload.items() if key != "created"})


def _owner(owner):
    if not isinstance(owner, str) or not owner or len(owner) > 2000:
        raise SyncError("Sign in before using project sharing or synchronization.")
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()


def _text(value, limit, blank=False):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value or (not blank and not value.strip()):
        raise SyncError("Project bundle contains invalid or oversized text.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise SyncError("Project bundle contains invalid text encoding.") from None
    return value


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise SyncError("Project bundle contains an invalid content identifier.")
    return value


def _key(password, salt):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise SyncError("Use a sharing password of 12–1,024 characters.")
    try:
        encoded = password.encode("utf-8")
    except UnicodeError:
        raise SyncError("The sharing password contains invalid characters.") from None
    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(encoded)


def _seal(payload, password):
    raw = _json(payload).encode("utf-8")
    if len(raw) > MAX_BUNDLE:
        raise SyncError("Project exceeds the 48 MiB portable-bundle limit.")
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(password, salt)).encrypt(nonce, raw, MAGIC + salt)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SyncError("Project bundle contains duplicate fields.")
        result[key] = value
    return result


def _open(data, password, *, allow_unfiled=False):
    overhead = len(MAGIC) + 16 + 12 + 16
    if not isinstance(data, bytes) or not overhead <= len(data) <= MAX_BUNDLE + overhead or not data.startswith(MAGIC):
        raise SyncError("Choose a supported APRIL project bundle within 48 MiB.")
    pos = len(MAGIC)
    salt, nonce, ciphertext = data[pos:pos+16], data[pos+16:pos+28], data[pos+28:]
    try:
        raw = AESGCM(_key(password, salt)).decrypt(nonce, ciphertext, MAGIC + salt)
        payload = json.loads(raw, object_pairs_hook=_unique_object,
                             parse_constant=lambda _: (_ for _ in ()).throw(SyncError("Invalid numeric data.")))
    except InvalidTag:
        raise SyncError("The password is incorrect or the project bundle was changed or damaged.") from None
    except (ValueError, UnicodeError, RecursionError):
        raise SyncError("The project bundle is not valid content.") from None
    return _validate_payload(payload, allow_unfiled=allow_unfiled)


def _init(store):
    with store.lock, store.db:
        store.db.executescript("""
            CREATE TABLE IF NOT EXISTS project_sync_meta(
                owner TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL,
                PRIMARY KEY(owner,name));
            CREATE TABLE IF NOT EXISTS project_sync_objects(
                owner TEXT NOT NULL, kind TEXT NOT NULL, global_id TEXT NOT NULL,
                local_id TEXT NOT NULL, PRIMARY KEY(owner,kind,global_id),
                UNIQUE(owner,kind,local_id));
            CREATE TABLE IF NOT EXISTS project_sync_seen(
                owner TEXT NOT NULL, project TEXT NOT NULL, kind TEXT NOT NULL,
                global_id TEXT NOT NULL, digest TEXT NOT NULL, local_id TEXT NOT NULL,
                PRIMARY KEY(owner,project,kind,global_id,digest));
            CREATE TABLE IF NOT EXISTS project_sync_heads(
                owner TEXT NOT NULL, project TEXT NOT NULL, folder TEXT NOT NULL,
                filename TEXT NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(owner,project,folder,filename));
            CREATE TABLE IF NOT EXISTS generated_images(
                id TEXT PRIMARY KEY,owner TEXT NOT NULL,chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                prompt TEXT NOT NULL,model TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL);
        """)
    from space_workspace import SpaceWorkspace
    SpaceWorkspace(store)


def _global_id(store, owner, kind, local_id):
    row = store.db.execute("SELECT global_id FROM project_sync_objects WHERE owner=? AND kind=? AND local_id=?",
                           (owner, kind, local_id)).fetchone()
    if row:
        return row[0]
    store.db.execute("INSERT INTO project_sync_objects VALUES(?,?,?,?)", (owner, kind, local_id, local_id))
    return local_id


def _lookup(store, owner, kind, global_id):
    table = {"chat": "chats", "document": "draft_documents", "file": "library_files", "image":"generated_images", "space":"space_items"}[kind]
    row = store.db.execute("SELECT local_id FROM project_sync_objects WHERE owner=? AND kind=? AND global_id=?",
                           (owner, kind, global_id)).fetchone()
    local = row[0] if row else global_id
    found = store.db.execute("SELECT id FROM " + table + " WHERE id=? AND owner=?", (local, owner)).fetchone()
    return local if found else None


def _register(store, owner, kind, global_id, local_id):
    store.db.execute("INSERT OR REPLACE INTO project_sync_objects VALUES(?,?,?,?)", (owner, kind, global_id, local_id))


def _instruction_history(store, owner, project, instructions, history=None):
    key = "instruction-history:" + project
    if history is None:
        row = store.db.execute("SELECT value FROM project_sync_meta WHERE owner=? AND name=?", (owner, key)).fetchone()
        history = json.loads(row[0]) if row else []
    current = _hash(instructions)
    if not history or history[-1] != current:
        history = [*history, current]
    history = history[-200:]
    store.db.execute("INSERT INTO project_sync_meta VALUES(?,?,?) ON CONFLICT(owner,name) DO UPDATE SET value=excluded.value",
                     (owner, key, _json(history)))
    return history


def _attachment(row):
    if not isinstance(row, dict) or set(row) - {"name", "size", "part", "index"} or not {"name", "size", "part"} <= set(row):
        raise SyncError("Invalid portable attachment.")
    name = _text(row["name"], 180)
    if "/" in name or "\\" in name or any(ord(c) < 32 for c in name):
        raise SyncError("Portable attachments must have ordinary filenames.")
    if type(row["size"]) is not int or not 0 <= row["size"] <= MAX_FILE_BYTES:
        raise SyncError("Portable attachment exceeds 32 MiB.")
    part = row["part"]
    if not isinstance(part, dict):
        raise SyncError("Invalid portable attachment body.")
    kind = part.get("type")
    if kind == "input_text" and set(part) == {"type", "text"}:
        _text(part["text"], 161000, True)
    elif kind in ("input_image", "input_file"):
        key = "image_url" if kind == "input_image" else "file_data"
        expected = {"type", key} | ({"filename"} if kind == "input_file" else set())
        if set(part) != expected:
            raise SyncError("Invalid portable media attachment.")
        if kind == "input_file" and part["filename"] != name:
            raise SyncError("Attachment filename does not match its content record.")
        value = part[key]
        allowed = ("image/png", "image/jpeg", "image/webp", "image/gif") if kind == "input_image" else (
            "application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if not isinstance(value, str) or len(value) > MAX_REQUEST_BYTES or "," not in value:
            raise SyncError("Invalid portable media attachment.")
        header, encoded = value.split(",", 1)
        if header not in {"data:" + mime + ";base64" for mime in allowed}:
            raise SyncError("External attachment URLs cannot be imported.")
        try:
            raw = base64.b64decode(encoded, validate=True)
            if not raw or len(raw) > (MAX_IMAGE_BYTES if kind=="input_image" else MAX_FILE_BYTES):
                raise ValueError()
        except (ValueError, TypeError):
            raise SyncError("Invalid attachment encoding or size.") from None
    else:
        raise SyncError("Unsupported portable attachment type.")
    result = {"name": name, "size": row["size"], "part": part}
    index = row.get("index")
    if isinstance(index, dict):
        result["index"] = {"text": _text(index.get("text", ""), 180000, True),
                           "status": _text(index.get("status", "unknown"), 40),
                           "truncated": bool(index.get("truncated", False)),
                           "units": index.get("units", 0) if type(index.get("units", 0)) is int and 0 <= index.get("units", 0) <= 100000 else 0}
    return result


def _validate_payload(payload, *, allow_unfiled=False):
    required = {"schema", "owner", "project", "chats", "documents", "files", "created"}
    if not isinstance(payload, dict) or not required <= set(payload) or set(payload)-required-{"images", "space"} or type(payload.get("schema")) is not int or payload.get("schema") != 1:
        raise SyncError("Unsupported portable project schema.")
    if not isinstance(payload["owner"], str) or not re.fullmatch(r"[0-9a-f]{64}", payload["owner"]):
        raise SyncError("Invalid project account identity.")
    if type(payload["created"]) not in (int, float) or not math.isfinite(payload["created"]):
        raise SyncError("Invalid bundle timestamp.")
    project = payload["project"]
    if not isinstance(project, dict) or set(project) not in ({"name", "instructions", "retrieval_enabled"}, {"name", "instructions", "retrieval_enabled", "instruction_history"}):
        raise SyncError("Invalid portable project settings.")
    _text(project["name"], 100, allow_unfiled and project["name"]=="")
    if not project["name"] and (project["instructions"] or project["retrieval_enabled"] or payload.get("files") or payload.get("space")):
        raise SyncError("Unfiled conversations cannot carry shared project settings or files.")
    _text(project["instructions"], 8000, True)
    if type(project["retrieval_enabled"]) is not bool:
        raise SyncError("Invalid project retrieval setting.")
    history = project.setdefault("instruction_history", [_hash(project["instructions"])])
    if not isinstance(history, list) or not 1 <= len(history) <= 200 or any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in history) or history[-1] != _hash(project["instructions"]):
        raise SyncError("Invalid project instruction history.")
    for key, limit in (("chats", MAX_CHATS), ("documents", MAX_DOCUMENTS), ("files", MAX_FILES)):
        if not isinstance(payload[key], list) or len(payload[key]) > limit:
            raise SyncError("Portable project exceeds the content-count limit.")
    chat_ids, count = set(), 0
    for chat in payload["chats"]:
        if not isinstance(chat, dict) or set(chat) != {"id", "title", "archived", "messages"}:
            raise SyncError("Invalid portable conversation.")
        ident = _identifier(chat["id"])
        if ident in chat_ids:
            raise SyncError("Duplicate portable conversation.")
        chat_ids.add(ident)
        _text(chat["title"], 160)
        if type(chat["archived"]) is not bool or not isinstance(chat["messages"], list):
            raise SyncError("Invalid conversation metadata.")
        count += len(chat["messages"])
        if count > MAX_MESSAGES:
            raise SyncError("Portable project exceeds 5,000 messages.")
        for message in chat["messages"]:
            if not isinstance(message, dict) or set(message) != {"role", "body", "status", "files"}:
                raise SyncError("Invalid portable message.")
            if message["role"] not in ("user", "assistant") or message["status"] not in ("complete", "failed", "stopped"):
                raise SyncError("Portable messages cannot grant instructions or execution authority.")
            _text(message["body"], 500000, True)
            if not isinstance(message["files"], list) or len(message["files"]) > MAX_TURN_FILES:
                raise SyncError("Invalid portable message attachments.")
            message["files"] = [_attachment(row) for row in message["files"]]
            from attachments import attachment_size, MAX_REQUEST_BYTES
            if attachment_size(message["files"]) > MAX_REQUEST_BYTES:
                raise SyncError("Portable message attachments exceed the per-turn limit.")
    doc_ids = set()
    for doc in payload["documents"]:
        if not isinstance(doc, dict) or set(doc) != {"id", "chat_id", "title", "body", "history"}:
            raise SyncError("Invalid portable document.")
        ident = _identifier(doc["id"])
        if ident in doc_ids or doc["chat_id"] not in chat_ids:
            raise SyncError("Duplicate document or missing conversation.")
        doc_ids.add(ident)
        _text(doc["title"], 180)
        _text(doc["body"], 120000, True)
        if not isinstance(doc["history"], list) or not 1 <= len(doc["history"]) <= 200:
            raise SyncError("Invalid document revision history.")
        for revision in doc["history"]:
            if not isinstance(revision, dict) or set(revision) != {"title", "body"}:
                raise SyncError("Invalid document revision.")
            _text(revision["title"], 180)
            _text(revision["body"], 120000, True)
        if doc["history"][-1] != {"title": doc["title"], "body": doc["body"]}:
            raise SyncError("Document history does not match its current revision.")
    file_ids = set()
    for file in payload["files"]:
        if not isinstance(file, dict) or set(file) != {"id", "data"}:
            raise SyncError("Invalid project file.")
        ident = _identifier(file["id"])
        if ident in file_ids:
            raise SyncError("Duplicate project file.")
        file_ids.add(ident)
        file["data"] = _attachment(file["data"])
    images = payload.get("images", [])
    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise SyncError("Portable projects support up to 100 generated images.")
    image_ids = set()
    for image in images:
        if not isinstance(image, dict) or set(image) != {"id","chat_id","prompt","model","mime","data","created"}:
            raise SyncError("Invalid portable generated image.")
        ident = _identifier(image["id"])
        if ident in image_ids or image["chat_id"] not in chat_ids:
            raise SyncError("Duplicate generated image or missing conversation.")
        image_ids.add(ident)
        _text(image["prompt"], 16000)
        if not isinstance(image["model"],str) or not re.fullmatch(r"gpt-image-[a-zA-Z0-9.-]{1,60}", image["model"]):
            raise SyncError("Invalid generated-image model.")
        if type(image["created"]) not in (int,float) or not math.isfinite(image["created"]):
            raise SyncError("Invalid generated-image timestamp.")
        try:
            from media import check_image, MAX_IMAGE
            if not isinstance(image["data"],str) or len(image["data"]) > MAX_IMAGE*4//3+4:
                raise ValueError()
            raw = base64.b64decode(image["data"], validate=True)
            if check_image(raw) != image["mime"]:
                raise ValueError()
        except Exception:
            raise SyncError("Invalid or oversized generated-image content.") from None
    from space_portability import validate_space
    if "space" in payload:
        validate_space(payload["space"], chat_ids, doc_ids, file_ids)
    return payload


def _chat_snapshot(store, owner, local_id, global_id=None):
    chat = store.db.execute("SELECT * FROM chats WHERE owner=? AND id=?", (owner, local_id)).fetchone()
    if not chat:
        raise SyncError("Conversation is unavailable for this account.")
    messages, total = [], 0
    for row in store.db.execute("SELECT id,role,body,status FROM messages WHERE chat_id=? ORDER BY id", (local_id,)):
        if row["status"] == "streaming":
            raise SyncError("Finish or stop the active response before synchronizing this project.")
        stored = store.db.execute("SELECT data FROM message_files WHERE message_id=?", (row["id"],)).fetchone()
        # A portable transcript retains partial text, never local resume authority.
        status = "stopped" if row["status"] == "paused" else row["status"]
        message = {"role": row["role"], "body": row["body"], "status": status,
                   "files": json.loads(stored[0]) if stored else []}
        total += len(_json(message).encode("utf-8"))
        messages.append(message)
        if len(messages) > MAX_MESSAGES or total > MAX_BUNDLE:
            raise SyncError("Conversation exceeds the portable-project limit.")
    return {"id": global_id or _global_id(store, owner, "chat", local_id), "title": chat["title"],
            "archived": bool(chat["archived"]), "messages": messages}


def _export_payload(store, owner, project, *, allow_unfiled=False):
    _owner(owner)
    _text(project, 100, allow_unfiled and project=="")
    _init(store)
    with store.lock, store.db:
        row = store.db.execute("SELECT instructions FROM projects WHERE owner=? AND name=?", (owner, project)).fetchone()
        if not project and allow_unfiled:
            row=("",)
        if not row:
            raise SyncError("Select an existing named project.")
        enabled = store.db.execute("SELECT enabled FROM project_knowledge WHERE owner=? AND project=?", (owner, project)).fetchone()
        payload = {"schema": 1, "owner": _owner(owner), "project": {"name": project, "instructions": row[0], "retrieval_enabled": bool(enabled and enabled[0]),
                   "instruction_history": _instruction_history(store, owner, project, row[0])},
                   "chats": [], "documents": [], "files": [], "images": [], "created": time.time()}
        rows = store.db.execute("SELECT id FROM chats WHERE owner=? AND project=? ORDER BY id", (owner, project)).fetchall()
        if len(rows) > MAX_CHATS:
            raise SyncError("Portable projects support up to 200 conversations.")
        total, message_count = 0, 0
        mapping = {}
        def add(key, value):
            nonlocal total
            total += len(_json(value).encode("utf-8"))
            if total > MAX_BUNDLE:
                raise SyncError("Project exceeds the 48 MiB portable-bundle limit.")
            payload[key].append(value)
        for item in rows:
            snapshot = _chat_snapshot(store, owner, item[0])
            message_count += len(snapshot["messages"])
            if message_count > MAX_MESSAGES:
                raise SyncError("Portable project exceeds 5,000 messages.")
            mapping[item[0]] = snapshot["id"]
            add("chats", snapshot)
        for doc in store.db.execute("""SELECT d.* FROM draft_documents d JOIN chats c ON c.id=d.chat_id
                WHERE d.owner=? AND c.owner=? AND c.project=? ORDER BY d.id""", (owner, owner, project)):
            history = []
            history_size = 0
            for old in store.db.execute("SELECT title,body FROM draft_revisions WHERE document_id=? ORDER BY revision", (doc["id"],)):
                history_size += len(old["title"]) + len(old["body"])
                if history_size + total > MAX_BUNDLE:
                    raise SyncError("Document history exceeds the portable-bundle limit.")
                history.append(dict(old))
            add("documents", {"id": _global_id(store, owner, "document", doc["id"]), "chat_id": mapping[doc["chat_id"]],
                              "title": doc["title"], "body": doc["body"], "history": history})
        for file in store.db.execute("""SELECT f.id,f.data FROM library_files f JOIN project_file_links p ON p.file_id=f.id AND p.owner=f.owner
                WHERE f.owner=? AND p.owner=? AND p.project=? ORDER BY f.id""", (owner, owner, project)):
            add("files", {"id": _global_id(store, owner, "file", file["id"]), "data": json.loads(file["data"])})
        images = store.db.execute("""SELECT i.* FROM generated_images i JOIN chats c ON c.id=i.chat_id
            WHERE i.owner=? AND c.owner=? AND c.project=? ORDER BY i.created,i.id LIMIT ?""",
            (owner,owner,project,MAX_IMAGES+1)).fetchall()
        if len(images)>MAX_IMAGES:
            raise SyncError("Portable projects support up to 100 generated images. Export images separately or split the project.")
        for image in images:
            add("images", {"id":_global_id(store,owner,"image",image["id"]), "chat_id":mapping[image["chat_id"]],
                "prompt":image["prompt"], "model":image["model"], "mime":image["mime"],
                "data":base64.b64encode(image["data"]).decode("ascii"), "created":image["created"]})
        from space_portability import export_space
        payload["space"] = []
        if project:
            export_space(store, owner, project, add)
        if not payload["space"]:
            del payload["space"]  # retain compatibility for older text-only bundles
    return _validate_payload(payload, allow_unfiled=allow_unfiled)


def bundle_export(store, owner, project, password):
    """Create encrypted bytes; the caller chooses the native Save destination."""
    return _seal(_export_payload(store, owner, project), password)


def _seen(store, owner, project, kind, global_id, digest):
    row = store.db.execute("SELECT local_id FROM project_sync_seen WHERE owner=? AND project=? AND kind=? AND global_id=? AND digest=?",
                           (owner, project, kind, global_id, digest)).fetchone()
    if not row:
        return None
    table = {"chat": "chats", "document": "draft_documents", "file": "library_files", "image":"generated_images", "space":"space_items"}[kind]
    if kind == "chat":
        found = store.db.execute("SELECT id FROM chats WHERE id=? AND owner=? AND project=?", (row[0], owner, project)).fetchone()
    elif kind == "space":
        found = store.db.execute("SELECT id FROM space_items WHERE id=? AND owner=? AND project=?", (row[0], owner, project)).fetchone()
    elif kind == "document":
        found = store.db.execute("SELECT d.id FROM draft_documents d JOIN chats c ON c.id=d.chat_id WHERE d.id=? AND d.owner=? AND c.owner=? AND c.project=?",
                                 (row[0], owner, owner, project)).fetchone()
    else:
        found = store.db.execute("SELECT id FROM " + table + " WHERE id=? AND owner=?", (row[0], owner)).fetchone()
    return row[0] if found else None


def _remember(store, owner, project, kind, global_id, digest, local_id):
    store.db.execute("INSERT OR REPLACE INTO project_sync_seen VALUES(?,?,?,?,?,?)", (owner, project, kind, global_id, digest, local_id))


def _new_id(store, table, preferred=None):
    if preferred and not store.db.execute("SELECT 1 FROM " + table + " WHERE id=?", (preferred,)).fetchone():
        return preferred
    return str(uuid.uuid4())


def _messages_insert(store, chat_id, messages):
    for message in messages:
        cursor = store.db.execute("INSERT INTO messages(chat_id,role,body,status) VALUES(?,?,?,?)",
                                  (chat_id, message["role"], message["body"], message["status"]))
        if message["files"]:
            store.db.execute("INSERT INTO message_files VALUES(?,?)", (cursor.lastrowid, _json(message["files"])))


def _import_payload(store, owner, payload, as_shared=False):
    if type(as_shared) is not bool:
        raise SyncError("Invalid project sharing mode.")
    if payload["owner"] != _owner(owner) and not as_shared:
        raise SyncError("This project belongs to another account. Import it explicitly as a shared copy.")
    _init(store)
    project = payload["project"]["name"]
    result = {"project": project, "chats_added": 0, "chats_extended": 0, "documents_added": 0, "documents_updated": 0,
              "files_added": 0, "images_added":0, "space_added":0, "space_updated":0, "conflicts": [], "shared_copy": as_shared, "instructions_updated": False, "instructions_preserved_locally": False}
    with store.lock, store.db:
        if not as_shared:
            from conversation_moves import sync_filter
            payload = sync_filter(store.db, owner, payload)
        if as_shared:
            base = project[:70] + " (shared)"
            project = base
            number = 2
            while store.db.execute("SELECT 1 FROM projects WHERE owner=? AND name=?", (owner, project)).fetchone():
                project = base + " " + str(number)
                number += 1
            result["project"] = project
        existing = store.db.execute("SELECT instructions FROM projects WHERE owner=? AND name=?", (owner, project)).fetchone()
        if not project:
            existing=("",)
        if not existing:
            store.db.execute("INSERT INTO projects VALUES(?,?,?)", (owner, project, "" if as_shared else payload["project"]["instructions"]))
            store.db.execute("INSERT INTO project_knowledge VALUES(?,?,?)", (owner, project, 0 if as_shared else int(payload["project"]["retrieval_enabled"])))
            _instruction_history(store, owner, project, "" if as_shared else payload["project"]["instructions"], None if as_shared else payload["project"]["instruction_history"])
        elif existing[0] != payload["project"]["instructions"]:
            local_history = _instruction_history(store, owner, project, existing[0])
            if _hash(existing[0]) in payload["project"]["instruction_history"][:-1]:
                store.db.execute("UPDATE projects SET instructions=? WHERE owner=? AND name=?", (payload["project"]["instructions"], owner, project))
                _instruction_history(store, owner, project, payload["project"]["instructions"], payload["project"]["instruction_history"])
                result["instructions_updated"] = True
            elif _hash(payload["project"]["instructions"]) not in local_history:
                result["instructions_preserved_locally"] = True
        # Shared instructions remain visible for review without becoming active instructions.
        if as_shared or result["instructions_preserved_locally"]:
            result["incoming_instructions"] = payload["project"]["instructions"]
        chats = {}
        for remote in payload["chats"]:
            digest = _hash(remote)
            prior = None if as_shared else _seen(store, owner, project, "chat", remote["id"], digest)
            if prior:
                chats[remote["id"]] = prior
                continue
            local = None if as_shared else _lookup(store, owner, "chat", remote["id"])
            conflict = False
            if local:
                current = _chat_snapshot(store, owner, local, remote["id"])
                current_project = store.db.execute("SELECT project FROM chats WHERE owner=? AND id=?", (owner, local)).fetchone()[0]
                same_meta = current_project == project and current["title"] == remote["title"] and current["archived"] == remote["archived"]
                before, after = current["messages"], remote["messages"]
                if same_meta and after[:len(before)] == before:
                    if len(after) > len(before):
                        _messages_insert(store, local, after[len(before):])
                        store.db.execute("UPDATE chats SET updated=? WHERE owner=? AND id=?", (time.time(), owner, local))
                        result["chats_extended"] += 1
                elif same_meta and before[:len(after)] == after:
                    pass  # The local continuation is newer; never shorten it.
                else:
                    conflict = True
                    local = None
            if local is None:
                local = _new_id(store, "chats", remote["id"] if not as_shared and not conflict else None)
                title = (("Conflict: " if conflict else "") + remote["title"])[:160]
                store.db.execute("INSERT INTO chats(id,owner,title,updated,archived,project) VALUES(?,?,?,?,?,?)",
                                  (local, owner, title, time.time(), int(remote["archived"]), project))
                _messages_insert(store, local, remote["messages"])
                _register(store, owner, "chat", local if as_shared or conflict else remote["id"], local)
                result["chats_added"] += 1
                if conflict:
                    result["conflicts"].append({"kind": "chat", "title": remote["title"], "copy_id": local})
            chats[remote["id"]] = local
            if not as_shared:
                _remember(store, owner, project, "chat", remote["id"], digest, local)
        documents = {}
        files = {}
        for remote in payload["documents"]:
            digest = _hash(remote)
            prior = None if as_shared else _seen(store, owner, project, "document", remote["id"], digest)
            if prior:
                documents[remote["id"]] = prior
                continue
            local = None if as_shared else _lookup(store, owner, "document", remote["id"])
            chat_id = chats[remote["chat_id"]]
            current = store.db.execute("SELECT * FROM draft_documents WHERE id=? AND owner=?", (local, owner)).fetchone() if local else None
            conflict = False
            incoming = {"title": remote["title"], "body": remote["body"]}
            if current:
                value = {"title": current["title"], "body": current["body"]}
                history = [dict(r) for r in store.db.execute("SELECT title,body FROM draft_revisions WHERE document_id=? ORDER BY revision", (local,))]
                if current["chat_id"] == chat_id and value == incoming:
                    pass
                elif current["chat_id"] == chat_id and value in remote["history"][:-1] and current["revision"] < 200:
                    revision = current["revision"] + 1
                    now = time.time()
                    store.db.execute("UPDATE draft_documents SET title=?,body=?,revision=?,updated=? WHERE id=? AND owner=?", (remote["title"], remote["body"], revision, now, local, owner))
                    store.db.execute("INSERT INTO draft_revisions VALUES(?,?,?,?,?)", (local, revision, remote["title"], remote["body"], now))
                    result["documents_updated"] += 1
                elif current["chat_id"] == chat_id and incoming in history:
                    pass
                else:
                    local = None
                    conflict = True
            if local is None:
                if store.db.execute("SELECT count(*) FROM draft_documents WHERE owner=?", (owner,)).fetchone()[0] >= MAX_DOCUMENTS:
                    raise SyncError("Import would exceed the 200-document account limit.")
                local = _new_id(store, "draft_documents", remote["id"] if not as_shared and not conflict else None)
                now = time.time()
                title = (("Conflict: " if conflict else "") + remote["title"])[:180]
                history = remote["history"] if not conflict else [*remote["history"][:-1], {"title": title, "body": remote["body"]}]
                store.db.execute("INSERT INTO draft_documents VALUES(?,?,?,?,?,?,?,?)", (local, owner, chat_id, title, remote["body"], len(history), now, now))
                store.db.executemany("INSERT INTO draft_revisions VALUES(?,?,?,?,?)", [(local, i, old["title"], old["body"], now) for i, old in enumerate(history, 1)])
                _register(store, owner, "document", local if as_shared or conflict else remote["id"], local)
                result["documents_added"] += 1
                if conflict:
                    result["conflicts"].append({"kind": "document", "title": remote["title"], "copy_id": local})
            documents[remote["id"]] = local
            if not as_shared:
                _remember(store, owner, project, "document", remote["id"], digest, local)
        for remote in payload["files"]:
            digest = _hash(remote)
            local = None if as_shared else _seen(store, owner, project, "file", remote["id"], digest)
            if not local:
                local = None if as_shared else _lookup(store, owner, "file", remote["id"])
                old = store.db.execute("SELECT data FROM library_files WHERE owner=? AND id=?", (owner, local)).fetchone() if local else None
                conflict = bool(old and json.loads(old[0]) != remote["data"])
                if conflict:
                    local = None
                if not local:
                    data = _json(remote["data"])
                    size = len(data.encode("utf-8"))
                    count, total = store.db.execute("SELECT count(*),coalesce(sum(stored_bytes),0) FROM library_files WHERE owner=?", (owner,)).fetchone()
                    if count >= MAX_FILES or total + size > 64 * 1024 * 1024:
                        raise SyncError("Import would exceed the local file library limit.")
                    local = _new_id(store, "library_files", remote["id"] if not as_shared and not conflict else None)
                    store.db.execute("INSERT INTO library_files VALUES(?,?,?,?,?,?,?)", (local, owner, remote["data"]["name"], remote["data"]["size"], data, size, time.time()))
                    _register(store, owner, "file", local if as_shared or conflict else remote["id"], local)
                    result["files_added"] += 1
                    if conflict:
                        result["conflicts"].append({"kind": "file", "title": remote["data"]["name"], "copy_id": local})
                if not as_shared:
                    _remember(store, owner, project, "file", remote["id"], digest, local)
            store.db.execute("INSERT OR IGNORE INTO project_file_links VALUES(?,?,?,?)", (owner, project, local, time.time()))
            files[remote["id"]] = local
        for remote in payload.get("images",[]):
            chat_id = chats[remote["chat_id"]]
            digest = _hash({"image":remote,"chat_id":chat_id})
            if not as_shared and _seen(store,owner,project,"image",remote["id"],digest):
                continue
            local = None if as_shared else _lookup(store,owner,"image",remote["id"])
            old = store.db.execute("SELECT * FROM generated_images WHERE id=? AND owner=?",(local,owner)).fetchone() if local else None
            raw = base64.b64decode(remote["data"],validate=True)
            conflict = bool(old and (old["chat_id"] != chat_id or old["data"] != raw or old["prompt"] != remote["prompt"] or old["model"] != remote["model"] or old["mime"] != remote["mime"]))
            if conflict:
                local = None
            if local is None:
                local = _new_id(store,"generated_images",remote["id"] if not as_shared and not conflict else None)
                store.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)",
                    (local,owner,chat_id,remote["prompt"],remote["model"],remote["mime"],raw,remote["created"]))
                _register(store,owner,"image",local if as_shared or conflict else remote["id"],local)
                result["images_added"] += 1
                if conflict:
                    result["conflicts"].append({"kind":"image","title":remote["prompt"][:120],"copy_id":local})
            if not as_shared:
                _remember(store,owner,project,"image",remote["id"],digest,local)
        from space_portability import import_space
        import_space(store, owner, project, payload.get("space", []), chats, documents, files, result, as_shared)
    return result


def bundle_import(store, owner, data, password, as_shared=False):
    """Import validated content atomically; divergent work becomes a separate copy."""
    _owner(owner)
    return _import_payload(store, owner, _open(data, password), as_shared)


class SyncFolder:
    """Synchronize only on explicit run; the caller supplies a native-selected folder."""
    def __init__(self, store, owner, folder, password):
        self.store, self.owner = store, owner
        self.owner_hash = _owner(owner)
        self.folder = Path(folder)
        self.password = password
        _key(password, b"\0" * 16)  # Validate password before any folder read or write.
        _init(store)
        with store.lock, store.db:
            row = store.db.execute("SELECT value FROM project_sync_meta WHERE owner=? AND name='device'", (owner,)).fetchone()
            self.device = row[0] if row else uuid.uuid4().hex
            if not row:
                store.db.execute("INSERT INTO project_sync_meta VALUES(?,?,?)", (owner, "device", self.device))
        self.folder_key = hashlib.sha256(os.fsencode(os.path.abspath(self.folder))).hexdigest()

    @contextmanager
    def _directory(self, write=False):
        fd = lock = None
        try:
            if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
                raise SyncError("Secure folder synchronization is unavailable on this system.")
            fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            if write:
                import fcntl
                lock = os.open(".april-sync.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                if not stat.S_ISREG(os.fstat(lock).st_mode) or os.fstat(lock).st_nlink != 1:
                    raise SyncError("Choose an ordinary private synchronization folder.")
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SyncConflict("Another synchronization is using this folder. Try again when it finishes.") from None
            yield fd
        except (OSError, ImportError):
            raise SyncError("Could not securely open the selected synchronization folder.") from None
        finally:
            if lock is not None:
                os.close(lock)
            if fd is not None:
                os.close(fd)

    def _prefix(self, project=None):
        result = "april-sync-" + self.owner_hash[:16] + "-"
        return result + hashlib.sha256(project.encode("utf-8")).hexdigest()[:16] + "-" if project is not None else result

    def _read(self, fd, name):
        try:
            handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            return None
        with os.fdopen(handle, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BUNDLE + 100:
                raise SyncError("A synchronization snapshot is not an ordinary bounded file.")
            data = stream.read(MAX_BUNDLE + 101)
            if len(data) > MAX_BUNDLE + 100:
                raise SyncError("Synchronization snapshot exceeds 48 MiB.")
            return data

    def _snapshots(self, fd, project=None):
        names = sorted(name for name in os.listdir(fd) if name.startswith(self._prefix(project)) and name.endswith(".aprilproject"))
        if len(names) > MAX_SNAPSHOTS:
            raise SyncError("This folder has more than 32 snapshots for the selected scope. Choose a smaller folder or archive old device copies yourself.")
        result, total = [], 0
        for name in names:
            if len(name) > 240:
                raise SyncError("Invalid synchronization snapshot filename.")
            data = self._read(fd, name)
            if data is None:
                raise SyncConflict("A snapshot changed during synchronization. Try again.")
            total += len(data)
            if total > MAX_FOLDER_BYTES:
                raise SyncError("Selected synchronization snapshots exceed 128 MiB.")
            payload = _open(data, self.password, allow_unfiled=True)
            if payload["owner"] != self.owner_hash or (project is not None and payload["project"]["name"] != project):
                raise SyncError("Snapshot account or project does not match its selected scope.")
            result.append((name, hashlib.sha256(data).hexdigest(), payload))
        return result

    def available_projects(self):
        with self._directory() as fd:
            snapshots = self._snapshots(fd)
        return sorted({payload["project"]["name"] for _, _, payload in snapshots if payload["project"]["name"]})

    def status(self, project=None):
        if project is not None:
            _text(project, 100)
        with self._directory() as fd:
            snapshots = self._snapshots(fd, project)
        changed = 0
        with self.store.lock:
            for name, digest, payload in snapshots:
                old = self.store.db.execute("SELECT digest FROM project_sync_heads WHERE owner=? AND project=? AND folder=? AND filename=?",
                                            (self.owner, payload["project"]["name"], self.folder_key, name)).fetchone()
                changed += int(not old or old[0] != digest)
        local_changes = None
        if project is not None:
            with self.store.lock:
                local_exists = bool(self.store.db.execute("SELECT 1 FROM projects WHERE owner=? AND name=?", (self.owner, project)).fetchone())
            if local_exists:
                current = _export_payload(self.store, self.owner, project)
                mine = next((p for name, _, p in snapshots if name == self._prefix(project) + self.device + ".aprilproject"), None)
                local_changes = mine is None or _project_hash(current) != _project_hash(mine)
        return {"project": project, "snapshots": len(snapshots), "changed_snapshots": changed, "local_changes": local_changes,
                "available_projects": sorted({p["project"]["name"] for _, _, p in snapshots}),
                "runs_while_closed": False}

    def run_account(self, current):
        # Import projects from other Macs as well as new local projects.
        names=set(self.available_projects()) | {p["name"] for p in self.store.projects(self.owner)}
        results=[]
        for name in ["", *sorted(names)]:
            if not current():
                raise SyncError("Account sync disconnected.")
            results.append(self.run(name,allow_unfiled=True))
        return results

    def run(self, project, *, allow_unfiled=False):
        _text(project, 100, allow_unfiled and project=="")
        filename = self._prefix(project) + self.device + ".aprilproject"
        with self._directory(write=True) as fd:
            snapshots = self._snapshots(fd, project)
            original = next((digest for name, digest, _ in snapshots if name == filename), None)
            imports = []
            for _, _, payload in sorted(snapshots, key=lambda item: item[2]["created"]):
                imports.append(_import_payload(self.store, self.owner, payload))
            payload = _export_payload(self.store, self.owner, project, allow_unfiled=allow_unfiled)
            previous = next((p for name, _, p in snapshots if name == filename), None)
            current = self._read(fd, filename)
            if (hashlib.sha256(current).hexdigest() if current is not None else None) != original:
                raise SyncConflict("This device's snapshot changed during synchronization. Imported content was preserved; run again before publishing.")
            changed = previous is None or _project_hash(payload) != _project_hash(previous)
            data = _seal(payload, self.password) if changed else current
            if data is None:
                raise SyncConflict("This device's snapshot disappeared before publication.")
            temporary = ".april-sync-" + uuid.uuid4().hex + ".tmp"
            try:
                if changed:
                    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    with os.fdopen(handle, "wb") as output:
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                    # Check again immediately before replacing this device's own file.
                    current = self._read(fd, filename)
                    if (hashlib.sha256(current).hexdigest() if current is not None else None) != original:
                        raise SyncConflict("Snapshot changed before publication. No existing snapshot was overwritten.")
                    os.replace(temporary, filename, src_dir_fd=fd, dst_dir_fd=fd)
                    os.fsync(fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except FileNotFoundError:
                    pass
            digest = hashlib.sha256(data).hexdigest()
            with self.store.lock, self.store.db:
                for name, old_hash, _ in snapshots:
                    self.store.db.execute("INSERT OR REPLACE INTO project_sync_heads VALUES(?,?,?,?,?)",
                                          (self.owner, project, self.folder_key, name, old_hash))
                self.store.db.execute("INSERT OR REPLACE INTO project_sync_heads VALUES(?,?,?,?,?)",
                                      (self.owner, project, self.folder_key, filename, digest))
        return {"project": project, "snapshot": filename, "bytes": len(data), "published": changed, "imported_snapshots": len(imports),
                "conflicts": [conflict for item in imports for conflict in item["conflicts"]],
                "chats_added": sum(item["chats_added"] for item in imports),
                "chats_extended": sum(item["chats_extended"] for item in imports),
                "documents_added": sum(item["documents_added"] for item in imports),
                "documents_updated": sum(item["documents_updated"] for item in imports),
                "files_added": sum(item["files_added"] for item in imports),
                "space_added": sum(item["space_added"] for item in imports),
                "space_updated": sum(item["space_updated"] for item in imports), "encrypted": True,
                "instructions_updated": any(item["instructions_updated"] for item in imports),
                "instruction_conflicts": [{"project": item["project"], "incoming_instructions": item["incoming_instructions"]}
                                          for item in imports if item["instructions_preserved_locally"]],
                "transport": "selected_folder", "runs_while_closed": False}
