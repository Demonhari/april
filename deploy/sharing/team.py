"""Self-hosted named accounts with operator-defined per-project membership."""
import hashlib
import hmac
import json
import os
import re
import sqlite3


def label(value):
    if not isinstance(value,str) or not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,79}",value):
        raise ValueError()
    return value


def account(secret):
    if not isinstance(secret,str) or not re.fullmatch("[A-Za-z0-9_-]{43}",secret):
        return None
    rows=json.loads(os.getenv("APRIL_TEAM_ACCOUNTS","{}"))
    digest=hashlib.sha256(secret.encode()).hexdigest()
    matches=[]
    if not isinstance(rows,dict):
        raise ValueError()
    for name,profile in rows.items():
        label(name)
        if (not isinstance(profile,dict) or not isinstance(profile.get("projects"),dict)
                or not re.fullmatch("[a-f0-9]{64}",str(profile.get("sha256","")))):
            raise ValueError()
        if hmac.compare_digest(profile["sha256"],digest):
            matches.append((name,profile["projects"]))
    return matches[0] if len(matches)==1 else None


def team(db,token,data,now):
    auth=account(token)
    if not auth:
        return 403,{"error":"Use your team account key."}
    actor,projects=auth
    roles={"owner","editor","commenter","viewer"}
    if any(v not in roles or not label(k) for k,v in projects.items()):
        raise ValueError()
    if data=={"action":"projects"}:
        return 200,{"account":actor,"projects":projects}
    project=label(data.get("project"))
    role=projects.get(project)
    if role not in roles:
        return 403,{"error":"Check your membership."}
    db.row_factory=sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS team_files(project TEXT, file TEXT,version INTEGER,
        body TEXT,actor TEXT,at INTEGER,PRIMARY KEY(project,file,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS team_thread(id INTEGER PRIMARY KEY,project TEXT,
        file TEXT,version INTEGER,actor TEXT,kind TEXT,body TEXT,at INTEGER)""")
    op=data.get("action")
    base={"action","project"}
    if op=="list" and set(data)==base:
        return 200,{"role":role,"files":[dict(r) for r in db.execute("""SELECT file,MAX(version) version
            FROM team_files WHERE project=? GROUP BY file ORDER BY MAX(at) DESC LIMIT 200""",(project,))]}
    file=label(data.get("file"))
    base.add("file")
    args=(project,file)
    row=db.execute("SELECT * FROM team_files WHERE project=? AND file=? ORDER BY version DESC LIMIT 1",args).fetchone()
    version=row["version"] if row else 0
    if op=="read" and set(data) in (base,base|{"revision"}):
        if "revision" in data:
            if type(data["revision"]) is not int:
                raise ValueError()
            row=db.execute("SELECT * FROM team_files WHERE project=? AND file=? AND version=?",(*args,data["revision"])).fetchone()
        if not row:
            return 404,{"error":"Choose a saved team document."}
        thread=[dict(r) for r in db.execute("""SELECT actor,kind,body,version,at FROM team_thread
            WHERE project=? AND file=? ORDER BY id DESC LIMIT 50""",args)]
        return 200,dict(row)|{"role":role,"latest":version,"thread":thread[::-1]}
    if (op not in ("save","message","request","proposal") or set(data)!=base|{"body","version"}
            or type(data["version"]) is not int):
        raise ValueError()
    body=data["body"]
    maximum=100000 if op in ("save","proposal") else 2000
    if (not isinstance(body,str) or not body.strip() or len(body)>maximum or "\0" in body
            or token in body or len(body.encode())>420000):
        raise ValueError()
    if role=="viewer" or op in ("save","proposal") and role not in ("owner","editor"):
        return 403,{"error":"Your role does not allow this change."}
    if data["version"]!=version or not version and op!="save":
        return 409,{"error":"The document changed. Review it before saving."}
    if op in ("save","proposal"):
        version+=1
        db.execute("INSERT INTO team_files VALUES(?,?,?,?,?,?)",(*args,version,body,actor,now))
        if op=="proposal":
            db.execute("INSERT INTO team_thread VALUES(NULL,?,?,?,?,?,?,?)",
                       (*args,version,actor,op,"Published a reviewed APRIL revision.",now))
    else:
        db.execute("INSERT INTO team_thread VALUES(NULL,?,?,?,?,?,?,?)",(*args,version,actor,op,body,now))
    return 200,{"version":version,"actor":actor}
