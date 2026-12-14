"""Optional standalone text collaboration. No access to APRIL accounts or tools."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

if __package__:
    from . import live, members, team
else:
    import live, members, team

ROOT = Path(__file__).resolve().parent
LIMIT = 500_000


class Invalid(ValueError):
    pass


def fingerprint(value):
    if not isinstance(value,str) or not re.fullmatch("[A-Za-z0-9_-]{43}",value):
        raise Invalid()
    return hashlib.sha256(value.encode()).hexdigest()


def content(data):
    text = data.get("body")
    if not isinstance(text,str) or not 1 <= len(text) <= 120_000 or "\0" in text:
        raise Invalid()
    text.encode()
    return text


def execute(db, op, data, token, admin, now, account_key=None):
    if not isinstance(data,dict) or not isinstance(admin,str) or len(admin)<32:
        raise Invalid()
    if op=="team":
        return team.team(db,token,data,now)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS documents(
        id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
        view_hash TEXT NOT NULL UNIQUE, edit_hash TEXT UNIQUE,
        expires INTEGER NOT NULL, version INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS account_pages(
        doc TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE)""")
    live.setup(db,now)
    members.setup(db)
    db.execute("DELETE FROM documents WHERE expires<=?", (now,))
    if op in {"create","list","revoke","members","invite","remove"}:
        if not isinstance(token,str) or not hmac.compare_digest(token.encode(),admin.encode()):
            return 403, {"error":"Owner key required."}
        if op in ("invite","members","remove"):
            if op=="invite" and isinstance(data.get("id"),str) and db.execute(
                    "SELECT 1 FROM account_pages WHERE doc=?",(data["id"],)).fetchone():
                name=team.label(data.get("name"))
                if name not in json.loads(os.getenv("APRIL_TEAM_ACCOUNTS","{}")):
                    return 409,{"error":"Choose a configured team account."}
            return members.manage(db,op,data,fingerprint)
        if op=="list":
            rows = db.execute("SELECT id,title,expires,version,doc IS NOT NULL AS restricted FROM documents LEFT JOIN account_pages ON doc=id ORDER BY expires")
            return 200, {"pages":[{k:row[k] for k in row.keys() if k!="restricted" or row[k]} for row in rows]}
        if op=="revoke":
            if not isinstance(data.get("id"),str):
                raise Invalid()
            return 200, {"revoked":bool(db.execute("DELETE FROM documents WHERE id=?", (data["id"],)).rowcount)}
        title, hours, edit = data.get("title"), data.get("hours"), data.get("edit")
        if (not isinstance(title,str) or not title.strip() or len(title)>180 or not title.isprintable()
                or type(hours) is not int or not 1<=hours<=720 or type(edit) is not bool):
            raise Invalid()
        if db.execute("SELECT count(*) FROM documents").fetchone()[0]>=100:
            return 409, {"error":"Revoke an existing link first."}
        restricted=data.get("restricted",False)
        if type(restricted) is not bool:
            raise Invalid()
        if restricted:
            edit=False
        view, editor = secrets.token_urlsafe(32), secrets.token_urlsafe(32) if edit else None
        ident, expires = secrets.token_hex(16), now+hours*3600
        db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,1)",
                   (ident,title,content(data),fingerprint(view),fingerprint(editor) if edit else None,expires))
        if restricted:
            db.execute("INSERT INTO account_pages VALUES(?)",(ident,))
            return 201,{"id":ident,"restricted":True,"expires":expires}
        return 201, {"id":ident,"view":view,"edit":editor,"expires":expires}
    key = fingerprint(token)
    member=db.execute("SELECT * FROM invitations WHERE hashed=?",(key,)).fetchone()
    if member:
        row=db.execute("SELECT * FROM documents WHERE id=?",(member["doc"],)).fetchone()
    else:
        row = db.execute("SELECT * FROM documents WHERE view_hash=? OR edit_hash=?", (key,key)).fetchone()
    if not row:
        return 404, {"error":"Invalid, expired or revoked link."}
    if db.execute("SELECT 1 FROM account_pages WHERE doc=?",(row["id"],)).fetchone():
        identity=team.account(account_key)
        if not member or not identity or identity[0]!=member["name"]:
            return 403,{"error":"Use the team key assigned to this invitation."}
    editable = member["role"]=="edit" if member else row["edit_hash"] == key
    if op=="comment":
        return members.comment(db,row,member,data,now)
    if op=="splice":
        if not editable:
            return 403, {"error":"Read-only link."}
        return live.splice(db,row,data,now)
    if op=="update":
        if not editable:
            return 403, {"error":"Read-only link."}
        version = data.get("version")
        if type(version) is not int or version!=row["version"]:
            return 409, {"error":"Another person saved a change. Compare the latest text before saving."}
        body = content(data)
        if not db.execute("UPDATE documents SET body=?,version=version+1 WHERE id=? AND version=?",
                          (body,row["id"],version)).rowcount:
            return 409, {"error":"Reload and compare revisions."}
        db.execute("DELETE FROM edits WHERE doc=?",(row["id"],))
        return 200, {"version":version+1}
    if op!="read":
        raise Invalid()
    result = {name:row[name] for name in ("title","version","expires")}
    if "session" in data:
        if not editable:
            return 403, {"error":"Read-only link."}
        result["editors"]=live.presence(db,row["id"],data["session"],now)
    if data.get("version")!=row["version"]:
        result["body"]=row["body"]
    if member:
        result.update(member=member["name"],can_comment=member["role"] in ("comment","edit"))
    if member or editable:
        result["comments"]=[dict(r) for r in db.execute("SELECT name,version,note,created FROM feedback WHERE doc=? ORDER BY rowid DESC LIMIT 50",(row["id"],))]
    return 200, {**result,"editable":editable}


def application(environ, start_response):
    path = environ["PATH_INFO"]
    def send(status, value, mime="application/json"):
        if mime=="application/json":
            value = json.dumps(value).encode()
        start_response(str(status)+" "+{200:"OK",201:"Created",400:"Bad Request",403:"Forbidden",
            404:"Not Found",409:"Conflict",503:"Unavailable"}[status],
            [("Cache-Control","no-store"),("Content-Type",mime+"; charset=utf-8"),
             ("Content-Length",str(len(value))),("X-Content-Type-Options","nosniff"),
             ("Referrer-Policy","no-referrer"),("X-Frame-Options","DENY"),
             ("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; "
              "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")])
        return [value]
    if environ["REQUEST_METHOD"]=="GET":
        if path=="/healthz":
            db_path = os.getenv("APRIL_SHARE_DB","")
            if len(os.getenv("APRIL_PUBLISH_KEY","")) < 32 or not os.path.isabs(db_path):
                return send(503,{"ok":False})
            try:
                db = sqlite3.connect(db_path, timeout=2)
                try:
                    db.execute("BEGIN IMMEDIATE")
                    db.rollback()
                finally:
                    db.close()
            except sqlite3.Error:
                return send(503,{"ok":False})
            return send(200,{"ok":True})
        assets={"/":("index.html","text/html"),"/ui.js":("ui.js","text/javascript"),"/ui.css":("ui.css","text/css")}
        if path in assets:
            filename,mime=assets[path]
            return send(200,(ROOT/filename).read_bytes(),mime)
    if environ["REQUEST_METHOD"]!="POST" or path not in {"/team","/create","/list","/read","/update","/revoke","/splice","/members","/remove","/invite","/comment"}:
        return send(404,{})
    try:
        key = os.environ["APRIL_PUBLISH_KEY"]
        db_path = os.environ["APRIL_SHARE_DB"]
        if len(key)<32 or not os.path.isabs(db_path):
            raise KeyError()
        size=int(environ.get("CONTENT_LENGTH") or 0)
        if (not 1<=size<=LIMIT or environ.get("CONTENT_TYPE")!="application/json"
                or not environ.get("HTTP_AUTHORIZATION","").startswith("Bearer ")):
            raise Invalid()
        raw = environ["wsgi.input"].read(size)
        if len(raw)!=size:
            raise Invalid()
        data = json.loads(raw.decode("utf-8"))
        db = sqlite3.connect(db_path,timeout=5)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE")
                result = execute(db,path[1:],data,environ["HTTP_AUTHORIZATION"][7:],key,int(time.time()),
                                 environ.get("HTTP_X_APRIL_ACCOUNT"))
        finally:
            db.close()
        return send(*result)
    except (ValueError,RecursionError,OverflowError):
        return send(400,{"error":"Check the file, key and size limits."})
    except (KeyError,OSError,sqlite3.Error):
        return send(503,{"error":"Check service setup and storage."})
