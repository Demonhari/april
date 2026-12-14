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
    if op=="search" and set(data)==base|{"query"}:
        query=data["query"]
        if not isinstance(query,str) or not 1<=len(query)<=500 or token in query:
            raise ValueError()
        terms=list(dict.fromkeys(re.findall(r"\w{2,}",query.casefold())))[:12]
        _,current=board(db,actor,role,project,{"project":project,"action":"board"},now)
        hits=[]
        def include(name,content):
            text=content.casefold()
            offsets=[text.find(term) for term in terms if term in text]
            if offsets:
                start=max(0,min(offsets)-300)
                hits.append((len(offsets),name,content[start:start+1800]))
        include("Project context",current["context"])
        for entry in current.get("sources",[]):
            include(entry["title"],entry["body"])
        for entry in current["thread"]:
            include("Board · "+entry["actor"],entry["body"])
        for file,version,body in db.execute("""SELECT f.file,f.version,f.body FROM team_files f
            JOIN (SELECT file,max(version) v FROM team_files WHERE project=? GROUP BY file) h
            ON h.file=f.file AND h.v=f.version WHERE f.project=? ORDER BY f.at DESC LIMIT 200""",(project,project)):
            include(file+" v"+str(version),body)
        for file,actor_name,body in db.execute("SELECT file,actor,body FROM team_thread WHERE project=? ORDER BY id DESC LIMIT 200",(project,)):
            include(file+" · "+actor_name,body)
        hits.sort(key=lambda row:-row[0])
        return 200,{"project":project,"version":current["version"],"results":[{"source":h[1],"text":h[2]} for h in hits[:8]]}
    if op in ("board","post","context","schedule","claim","complete","retire","source","unsource"):
        if token in str(data):
            raise ValueError()
        return board(db,actor,role,project,data,now)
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


def board(db,actor,role,project,request,now):
    """One version across team context, discussion and human-claimed due work."""
    db.execute("""CREATE TABLE IF NOT EXISTS project_boards(
        project TEXT PRIMARY KEY,version INTEGER NOT NULL,state TEXT NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO project_boards VALUES(?,1,?)",
               (project,json.dumps({"context":"","thread":[],"tasks":[]})))
    revision,raw=db.execute("SELECT version,state FROM project_boards WHERE project=?",(project,)).fetchone()
    state=json.loads(raw)
    op=request["action"]
    if op=="board":
        if set(request)!={"action","project"}:
            raise ValueError()
    else:
        if role=="viewer" or (op!="post" and role not in ("editor","owner")):
            return 403,{"error":"Your role cannot change this board."}
        if type(request.get("version")) is not int or request["version"]!=revision:
            return 409,{"error":"Refresh the project board."}
        base={"project","version","action"}
        if op=="source":
            if (set(request)!=base|{"title","body","kind"} or request["kind"] not in ("Conversation","Document")
                    or not isinstance(request["title"],str) or not request["title"].isprintable()
                    or not 1<=len(request["title"].strip())<=100 or not isinstance(request["body"],str)
                    or not 1<=len(request["body"].strip())<=12000 or "\0" in request["body"]):
                raise ValueError()
            sources=state.setdefault("sources",[])
            if len(sources)>=10:
                return 409,{"error":"Remove a shared source first."}
            sources.append({"id":revision,"actor":actor,"at":now,"title":request["title"],
                            "kind":request["kind"],"body":request["body"]})
        elif op=="unsource":
            if role!="owner" or set(request)!=base|{"id"} or type(request["id"]) is not int:
                return 403,{"error":"Ask a project owner to remove this source."}
            old=state.get("sources",[])
            state["sources"]=[r for r in old if r["id"]!=request["id"]]
            if len(state["sources"])==len(old):
                raise ValueError()
        elif op in ("post","context","schedule"):
            if set(request)!=base|{"body"} or not isinstance(request["body"],str):
                raise ValueError()
            body=request["body"].strip()
            if not 1<=len(body)<=2000 or "\0" in body:
                raise ValueError()
            if op=="post":
                state["thread"]=(state["thread"]+[{"body":body,"actor":actor,"at":now}])[-100:]
            elif op=="context":
                state["context"]=body
            else:
                if len(state["tasks"])>=50:
                    raise ValueError()
                state["tasks"].append({"id":revision,"body":body,"due":int(now),"claimed":"","last":None})
        elif op in ("claim","complete","retire"):
            if set(request)!=base|{"id"} or type(request["id"]) is not int:
                raise ValueError()
            row=next((r for r in state["tasks"] if r["id"]==request["id"]),None)
            if not row:
                raise ValueError()
            if op=="retire" and role=="owner":
                state["tasks"].remove(row)
            elif op=="claim" and not row["claimed"] and row["due"]<=now:
                row["claimed"]=actor
            elif op=="complete" and row["claimed"]==actor:
                row.update(claimed="",last={"actor":actor,"at":now},due=int(now)+86400)
            else:
                return 409,{"error":"Check task ownership or due time."}
        else:
            raise ValueError()
        changed=db.execute("UPDATE project_boards SET state=?,version=version+1 WHERE project=? AND version=?",
                           (json.dumps(state),project,revision))
        if changed.rowcount!=1:
            return 409,{"error":"Refresh the board."}
        revision+=1
    return 200,dict(state,version=revision,project=project,account=actor,role=role)
