"""Bounded text operation transforms. History stores offsets and lengths, never deleted text."""
import re

WINDOW = 100
CONFLICT = (409, {"error":"Compare the latest text before saving. Your draft stays in this tab."})


def setup(db, now):
    db.execute("""CREATE TABLE IF NOT EXISTS edits(
        doc TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        version INTEGER NOT NULL,request TEXT NOT NULL,position INTEGER NOT NULL,
        removed INTEGER NOT NULL,inserted INTEGER NOT NULL,prior_size INTEGER NOT NULL,
        PRIMARY KEY(doc,version),UNIQUE(doc,request))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editors(
        doc TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        session TEXT NOT NULL, seen INTEGER NOT NULL,PRIMARY KEY(doc,session))""")
    db.execute("DELETE FROM editors WHERE seen<=?", (now-12,))


def presence(db, doc, session, now):
    if not isinstance(session,str) or not re.fullmatch("[a-f0-9]{32}",session):
        raise ValueError()
    if db.execute("SELECT count(*) FROM editors WHERE doc=?", (doc,)).fetchone()[0] < 64:
        db.execute("INSERT OR REPLACE INTO editors VALUES(?,?,?)",(doc,session,now))
    else:
        db.execute("UPDATE editors SET seen=? WHERE doc=? AND session=?",(now,doc,session))
    return db.execute("SELECT count(*) FROM editors WHERE doc=?",(doc,)).fetchone()[0]


def transform(start, count, prior):
    """Earlier inserts precede simultaneous inserts at the same offset."""
    left = prior["position"]
    end = left+prior["removed"]
    if end <= start:
        return start+prior["inserted"]-prior["removed"]
    if start+count <= left:
        return start
    return None


def splice(db, doc, request, now):
    keys={"version","start","remove","text","session","request"}
    if set(request)!=keys:
        raise ValueError()
    version, start, count, text, session, ident = (request[k] for k in
                        ("version","start","remove","text","session","request"))
    if (not all(type(n) is int and 0<=n<=120000 for n in (start,count))
            or type(version) is not int or version<1 or not isinstance(text,str)
            or len(text)>120000 or "\0" in text or not (count or text)
            or not isinstance(ident,str) or not re.fullmatch("[0-9a-f]{32}",ident)):
        raise ValueError()
    text.encode()
    key, revision = doc["id"],doc["version"]
    if version > revision or revision-version>WINDOW:
        return CONFLICT
    if db.execute("SELECT 1 FROM edits WHERE doc=? AND request=?",(key,ident)).fetchone():
        return CONFLICT
    previous = db.execute("""SELECT * FROM edits WHERE doc=? AND version>?
                         ORDER BY version LIMIT ?""",(key,version,WINDOW)).fetchall()
    if len(previous)!=revision-version:
        # An explicit full save or an expired operation window requires reconciliation.
        return CONFLICT
    for offset,edit in enumerate(previous,1):
        if edit["version"]!=version+offset or start+count>edit["prior_size"]:
            return CONFLICT
        start = transform(start,count,edit)
        if start is None:
            return CONFLICT
    before = doc["body"]
    if start+count>len(before):
        raise ValueError()
    after = before[:start]+text+before[start+count:]
    if not 1<=len(after)<=120000:
        raise ValueError()
    if not db.execute("UPDATE documents SET body=?,version=version+1 WHERE id=? AND version=?",
                      (after,key,revision)).rowcount:
        return CONFLICT
    db.execute("INSERT INTO edits VALUES(?,?,?,?,?,?,?)",
               (key,revision+1,ident,start,count,len(text),len(before)))
    db.execute("DELETE FROM edits WHERE doc=? AND version<=?",(key,revision+1-WINDOW))
    return 200, {"version":revision+1,"body":after,"merged":revision!=version,
                 "title":doc["title"],"editable":True,"expires":doc["expires"],
                 "editors":presence(db,key,session,now)}
