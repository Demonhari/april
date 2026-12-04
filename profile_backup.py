"""Explicit encrypted profile transfer, separate from project sharing and grants."""
import hashlib
import json
import os
import time
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from project_sync import _key, _owner, _json, _text, _unique_object, SyncError

MAGIC = b"APRIL-PROFILE\x00\x01"
MAX_BYTES = 8 * 1024 * 1024


def _init(store):
    from extension_skills import InstructionSkills
    InstructionSkills(store)
    with store.lock, store.db:
        store.db.execute("""CREATE TABLE IF NOT EXISTS profile_import_conflicts(
            id TEXT PRIMARY KEY,owner TEXT NOT NULL,kind TEXT NOT NULL,title TEXT NOT NULL,
            incoming TEXT NOT NULL,current TEXT NOT NULL,created REAL NOT NULL,
            UNIQUE(owner,kind,title,incoming))""")


def snapshot(store, owner):
    _init(store)
    with store.lock:
        prefs = store.settings(owner)
        memories = [dict(row) for row in store.db.execute(
            "SELECT memory_key AS key,content,category FROM memories WHERE owner=? AND state='active' ORDER BY memory_key,content", (owner,))]
        skills = [dict(row) for row in store.db.execute(
            "SELECT title,description,instructions FROM instruction_skills WHERE owner=? ORDER BY title,instructions", (owner,))]
    return validate({"schema":1,"owner":_owner(owner),"preferences":{key:prefs[key] for key in ("instructions","memory","theme")},
                     "memories":memories,"skills":skills})


def fingerprint(store, owner):
    return hashlib.sha256(_json(snapshot(store,owner)).encode()).hexdigest()


def validate(value):
    if not isinstance(value,dict) or set(value)!={"schema","owner","preferences","memories","skills"} or type(value["schema"]) is not int or value["schema"]!=1:
        raise SyncError("Unsupported account profile.")
    import re
    if not isinstance(value["owner"],str) or not re.fullmatch(r"[a-f0-9]{64}",value["owner"]):
        raise SyncError("Invalid account profile identity.")
    prefs=value["preferences"]
    if not isinstance(prefs,dict) or set(prefs)!={"instructions","memory","theme"} or prefs["theme"] not in ("system","light","dark"):
        raise SyncError("Invalid profile preferences.")
    _text(prefs["instructions"],8000,True)
    _text(prefs["memory"],12000,True)
    if not isinstance(value["memories"],list) or len(value["memories"])>300 or not isinstance(value["skills"],list) or len(value["skills"])>100:
        raise SyncError("Account profile exceeds memory or skill limits.")
    from memory import _key as memory_key, _content
    from extension_skills import _text as skill_text
    for row in value["memories"]:
        if not isinstance(row,dict) or set(row)!={"key","content","category"} or row["category"] not in ("fact","preference","project"):
            raise SyncError("Invalid profile memory.")
        try:
            if memory_key(row["key"])!=row["key"] or _content(row["content"])!=row["content"]:
                raise ValueError()
        except Exception:
            raise SyncError("Invalid profile memory text.") from None
    for row in value["skills"]:
        if not isinstance(row,dict) or set(row)!={"title","description","instructions"}:
            raise SyncError("Invalid profile skill.")
        try:
            for key,limit,required in (("title",100,True),("description",500,False),("instructions",24000,True)):
                skill_text(row[key],limit,key,required)
        except Exception:
            raise SyncError("Invalid profile skill text.") from None
    if len(_json(value).encode())>MAX_BYTES:
        raise SyncError("Account profile exceeds 8 MiB.")
    return value


def export_profile(store,owner,password):
    payload = _json(snapshot(store,owner)).encode()
    salt,nonce = os.urandom(16),os.urandom(12)
    return MAGIC+salt+nonce+AESGCM(_key(password,salt)).encrypt(nonce,payload,MAGIC+salt)


def read_profile(data,password,owner):
    overhead=len(MAGIC)+16+12+16
    if not isinstance(data,bytes) or not overhead<=len(data)<=MAX_BYTES+overhead or not data.startswith(MAGIC):
        raise SyncError("Choose an APRIL profile backup within 8 MiB.")
    at=len(MAGIC)
    salt,nonce=data[at:at+16],data[at+16:at+28]
    try:
        raw=AESGCM(_key(password,salt)).decrypt(nonce,data[at+28:],MAGIC+salt)
        payload=validate(json.loads(raw,object_pairs_hook=_unique_object))
    except InvalidTag:
        raise SyncError("Incorrect passphrase or damaged profile backup.") from None
    except (ValueError,UnicodeError,RecursionError):
        raise SyncError("Invalid profile backup.") from None
    if payload["owner"]!=_owner(owner):
        raise SyncError("Profile backups can only be restored to the same verified account.")
    return payload


def conflicts(store,owner):
    _init(store)
    with store.lock:
        return [dict(row) for row in store.db.execute(
            "SELECT id,kind,title,incoming,current,created FROM profile_import_conflicts WHERE owner=? ORDER BY created DESC LIMIT 300",(owner,))]


def apply_profile(store,owner,payload,expected_fingerprint):
    """Merge reviewed content; preserve conflicting local values and all grants."""
    payload=validate(payload)
    if payload["owner"]!=_owner(owner):
        raise SyncError("Profile belongs to another account.")
    _init(store)
    result={"settings_added":[],"memories_added":0,"memories_pending":0,"skills_added":0,"conflicts":0}
    with store.lock,store.db:
        # The native review can stay open while a previous background save finishes.
        # Never apply a review to a different local profile than the one shown.
        current=snapshot(store,owner)
        if hashlib.sha256(_json(current).encode()).hexdigest()!=expected_fingerprint:
            raise SyncError("The local profile changed during review. Review the backup again.")
        prefs=store.settings(owner)
        def conflict(kind,title,incoming,local):
            count=store.db.execute("SELECT count(*) FROM profile_import_conflicts WHERE owner=?",(owner,)).fetchone()[0]
            if count>=1000:
                raise SyncError("Profile conflict history is full. Export and resolve existing conflicts first.")
            store.db.execute("INSERT OR IGNORE INTO profile_import_conflicts VALUES(?,?,?,?,?,?,?)",
                (str(uuid.uuid4()),owner,kind,title,incoming,local,time.time()))
            result["conflicts"]+=1
        for key,incoming in payload["preferences"].items():
            before=prefs[key]
            default="system" if key=="theme" else ""
            if before==incoming or incoming==default:
                continue
            if before==default:
                prefs[key]=incoming
                result["settings_added"].append(key)
            else:
                conflict("preference",key,incoming,before)
        store.db.execute("INSERT INTO preferences VALUES(?,?) ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings",(owner,_json(prefs)))
        for row in payload["memories"]:
            if store.db.execute("SELECT 1 FROM memories WHERE owner=? AND memory_key=? AND content=?",(owner,row["key"],row["content"])).fetchone():
                continue
            count=store.db.execute("SELECT count(*) FROM memories WHERE owner=?",(owner,)).fetchone()[0]
            if count>=300:
                raise SyncError("Restoring this profile would exceed the memory limit.")
            existing=store.db.execute("SELECT content FROM memories WHERE owner=? AND memory_key=? AND state='active'",(owner,row["key"])).fetchone()
            state="suggested" if existing else "active"
            now=time.time()
            store.db.execute("INSERT INTO memories(id,owner,memory_key,content,category,state,source_quote,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(uuid.uuid4()),owner,row["key"],row["content"],row["category"],state,"Explicitly imported account profile",now,now))
            result["memories_pending" if existing else "memories_added"]+=1
        for row in payload["skills"]:
            if store.db.execute("SELECT 1 FROM instruction_skills WHERE owner=? AND title IN (?,?) AND description=? AND instructions=?",
                (owner,row["title"],row["title"][:80]+" (imported copy)",row["description"],row["instructions"])).fetchone():
                continue
            count=store.db.execute("SELECT count(*) FROM instruction_skills WHERE owner=?",(owner,)).fetchone()[0]
            if count>=100:
                raise SyncError("Restoring this profile would exceed the skill limit.")
            title=row["title"]
            if store.db.execute("SELECT 1 FROM instruction_skills WHERE owner=? AND title=?",(owner,title)).fetchone():
                title=title[:80]+" (imported copy)"
            store.db.execute("INSERT INTO instruction_skills VALUES(?,?,?,?,?,?,?)",
                (str(uuid.uuid4()),owner,title,row["description"],row["instructions"],1,time.time()))
            result["skills_added"]+=1
    return result
