"""Owner-bound, portable saved conversation plus a reviewed Git text delta."""
import base64
import hashlib
import json
import os
import time
import unicodedata
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from chat import ChatError
from code_workspace import MAX_FILE, OMIT
from coding_paths import reviewable_path
from git_workspace import capture_source
import project_sync as sync
from worktree_changes import branch, _read, describe, apply_rows

MAGIC = b"APRIL-HANDOFF\x00\x01"


def _conversation(store, owner, chat_id):
    sync._init(store)
    with store.lock:
        chat = sync._chat_snapshot(store, owner, chat_id, global_id="chat")
        images, size = [], 0
        for row in store.db.execute("SELECT * FROM generated_images WHERE owner=? AND chat_id=?", (owner, chat_id)):
            size += len(row["data"])
            if size > sync.MAX_BUNDLE or len(images) >= sync.MAX_IMAGES:
                raise ChatError("The generated images exceed the portable conversation limit.")
            images.append(dict(id=str(uuid.uuid4()), chat_id="chat", prompt=row["prompt"],
                               model=row["model"], mime=row["mime"], created=row["created"],
                               data=base64.b64encode(row["data"]).decode()))
    return sync._validate_payload(dict(schema=1, owner=sync._owner(owner), created=time.time(),
        project=dict(name="", instructions="", retrieval_enabled=False), chats=[chat], images=images,
        documents=[], files=[]), allow_unfiled=True)


def export(store, workspace, owner, chat_id, password, staged, confirm):
    conversation = _conversation(store, owner, chat_id)
    snapshot = capture_source(workspace, owner, include_bodies=True, staged_only=staged)
    label = branch(workspace, owner)
    edits = {}
    for row in snapshot["changes"]:
        if (row.get("mode") and row["mode"] != row.get("base_mode", "100644")
                or row.get("content_kind", "text") != "text"):
            raise ChatError("Resolve binary, large or mode changes in Git before handing off.")
        edits[row["path"]] = row.get("body")
    if len(edits) > 100:
        raise ChatError("Limit the handoff to 100 changed paths.")
    raw = sync._json(dict(conversation=conversation, branch=label, head=snapshot["head"],
                          staged=staged, edits=edits)).encode()
    if len(raw) > sync.MAX_BUNDLE:
        raise ChatError("The conversation and changes exceed 48 MiB.")
    title = conversation["chats"][0]["title"]
    if not confirm(f"{title} · full saved history including attachments and generated images. "
                   "Check it for sensitive data before sharing the file. Only this account can import it.\n"
                   f"{workspace.folder} · {label} @ {snapshot['head']}\n"
                   f"{'Staged' if staged else 'Working tree'} text changes ({len(edits)}). "
                   "Protected and generated paths, ignored outputs, project settings and permissions are excluded.\n"
                   + "\n".join(edits)):
        return False
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(sync._key(password, salt)).encrypt(
        nonce, raw, MAGIC + salt + sync._owner(owner).encode())


def _open(data, owner, password):
    n = len(MAGIC)
    if not data.startswith(MAGIC) or not n + 44 <= len(data) <= sync.MAX_BUNDLE + n + 44:
        raise ChatError("Choose an APRIL handoff file up to 48 MiB.")
    salt = data[n:n+16]
    try:
        raw = AESGCM(sync._key(password, salt)).decrypt(
            data[n+16:n+28], data[n+28:], MAGIC + salt + sync._owner(owner).encode())
        payload = json.loads(raw, object_pairs_hook=sync._unique_object)
        item = sync._validate_payload(payload["conversation"], allow_unfiled=True)
        sync._text(payload["branch"], 512)
        if (item["owner"] != sync._owner(owner) or len(item["chats"]) != 1
                or not isinstance(payload["edits"], dict) or len(payload["edits"]) > 100
                or type(payload["staged"]) is not bool):
            raise ValueError()
        return payload
    except (InvalidTag, ValueError, RecursionError, KeyError, TypeError):
        raise ChatError("Invalid handoff, account or passphrase.") from None


def restore(store, workspace, owner, data, password, confirm, check):
    payload = _open(data, owner, password)
    item = payload["conversation"]
    chat = item["chats"][0]
    pinned = capture_source(workspace, owner)
    label = branch(workspace, owner)
    if payload["head"] != pinned["head"]:
        raise ChatError("Select a checkout at the exported commit " + sync._text(payload["head"], 40) + ".")
    modified = {c["path"] for c in pinned["changes"]}
    rows, seen, diff = [], set(), []
    for path, body in payload["edits"].items():
        key = unicodedata.normalize("NFC", path).casefold()
        if not reviewable_path(path) or OMIT.intersection(path.split("/")) or key in seen:
            raise ChatError("Unsupported or ambiguous handoff path.")
        seen.add(key)
        old = _read(workspace, owner, path)
        if old and not pinned["files"].get(path):
            raise ChatError("The destination contains an unlisted file at " + path)
        new = None
        if body is not None:
            raw = sync._text(body, MAX_FILE, True).encode()
            if len(raw) > MAX_FILE:
                raise ChatError("File exceeds the workspace limit.")
            new = (body, hashlib.sha256(raw).hexdigest(), old[2] if old else "100644")
        if old == new:
            continue
        if path in modified:
            raise ChatError("Resolve local changes first at " + path)
        rows.append((path, old, new))
        diff.append(describe(path, old, new))
    review = "".join(diff)
    if len(review) > 39000 or sum(len(o[0].encode()) for _, o, _ in rows if o) > 8000000:
        raise ChatError("This change set is too large for a complete review.")
    if not confirm(f"Copy {chat['title']} ({len(chat['messages'])} messages and attachments, "
            f"{len(item.get('images', []))} images) into a new saved conversation. "
            "Only open handoffs you made. Treat all content as untrusted.\n"
            f"{payload['branch']} ({'index' if payload['staged'] else 'working tree'}) → {workspace.folder} [{label}] "
            f"@ {pinned['head']}\nApply {len(rows)} changes as unstaged edits. "
            "Deleted files move to hidden sibling backups. New files remain after rollback.\n" + review):
        return False
    check()
    if capture_source(workspace, owner)["digest"] != pinned["digest"] or branch(workspace, owner) != label:
        raise ChatError("The destination changed. Review again.")
    sync._init(store)
    result = apply_rows(workspace, owner, rows, check) if rows else {"count": 0}
    check()
    ident = store._new_chat_id()
    with store.lock, store.db:
        store.db.execute("INSERT INTO chats(id,owner,title,updated,project) VALUES(?,?,?,?,?)",
                         (ident, owner, chat["title"], time.time(), ""))
        sync._messages_insert(store, ident, chat["messages"])
        for image in item.get("images", []):
            store.db.execute("INSERT INTO generated_images VALUES(?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()), owner, ident, image["prompt"], image["model"], image["mime"],
                 base64.b64decode(image["data"]), image["created"]))
    return dict(result, chat_id=ident)
