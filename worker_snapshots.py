"""Opaque, account-partitioned snapshot storage. No decryption keys on the worker."""
import base64
import hashlib
import re
import time

BLOCK=480000
MAX=48*1024**2+100
LIMIT=128*1024**2
NAME=re.compile(r"(?:april-sync-[a-f0-9]{16}-[a-f0-9]{16}-[a-f0-9]{32}\.aprilproject|profile-[a-f0-9]{32})")


def snapshots(worker,owner,method,data,error):
    if method!="POST" or not isinstance(data,dict):
        raise error("Choose a snapshot operation.")
    db=worker.db
    with worker.lock,db:
        db.execute("""CREATE TABLE IF NOT EXISTS encrypted_snapshots(
            owner TEXT,name TEXT,digest TEXT,body BLOB, PRIMARY KEY(owner,name))""")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshot_parts(
            owner TEXT,transfer TEXT,part INTEGER,body BLOB,created REAL,PRIMARY KEY(owner,transfer,part))""")
        if data=={"op":"list"}:
            return {"files":{name:[digest,size] for name,digest,size in db.execute(
                "SELECT name,digest,length(body) FROM encrypted_snapshots WHERE owner=?",(owner,))}}
        name=data.get("name")
        digest=data.get("digest")
        part=data.get("part")
        if (not isinstance(name,str) or not NAME.fullmatch(name) or not isinstance(digest,str)
                or not re.fullmatch("[a-f0-9]{64}",digest) or type(part) is not int or not 0<=part<=(MAX//BLOCK)):
            raise error("Invalid snapshot reference.")
        identity=(owner,name)
        saved=db.execute("SELECT digest FROM encrypted_snapshots WHERE owner=? AND name=?",identity).fetchone()
        current=saved[0] if saved else None
        if data.get("op")=="read":
            if current!=digest:
                raise error("Snapshot changed.",409)
            raw=db.execute("SELECT substr(body,?,?) FROM encrypted_snapshots WHERE owner=? AND name=?",
                           (part*BLOCK+1,BLOCK,*identity)).fetchone()[0]
            return {"data":base64.b64encode(raw).decode()}
        if (data.get("op")!="write" or not isinstance(data.get("data"),str)
                or len(data["data"])>640000 or type(data.get("last")) is not bool
                or "previous" not in data or data["previous"]!=current):
            raise error("Snapshot changed or invalid block.",409)
        block=base64.b64decode(data["data"],validate=True)
        if not 0<len(block)<=BLOCK or (len(block)!=BLOCK and not data["last"]):
            raise error("Invalid block length.")
        now=time.time()
        db.execute("DELETE FROM snapshot_parts WHERE created<?",(now-3600,))
        used=db.execute("SELECT coalesce(sum(length(body)),0) FROM snapshot_parts WHERE owner=?",(owner,)).fetchone()[0]
        if used+len(block)>LIMIT:
            raise error("Temporary upload limit reached.",413)
        transfer=name+digest
        db.execute("INSERT OR REPLACE INTO snapshot_parts VALUES(?,?,?,?,?)",(owner,transfer,part,block,now))
        if not data["last"]:
            return {"received":part}
        parts=list(db.execute("SELECT part,body FROM snapshot_parts WHERE owner=? AND transfer=? ORDER BY part",(owner,transfer)))
        body=b"".join(r[1] for r in parts)
        count,size=db.execute("""SELECT count(*),coalesce(sum(length(body)),0) FROM encrypted_snapshots
            WHERE owner=? AND name<>?""",identity).fetchone()
        if (count>=32 or size+len(body)>LIMIT or len(body)>MAX or not body.startswith(b"APRIL-PROJECT\0\1")
                or [r[0] for r in parts]!=list(range(part+1)) or hashlib.sha256(body).hexdigest()!=digest):
            raise error("Check the snapshot integrity, 32-file limit and 128 MiB quota.")
        db.execute("INSERT OR REPLACE INTO encrypted_snapshots VALUES(?,?,?,?)",(*identity,digest,body))
        db.execute("DELETE FROM snapshot_parts WHERE owner=? AND transfer=?",(owner,transfer))
        return {"stored":digest}
