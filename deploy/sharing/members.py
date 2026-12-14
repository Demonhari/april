"""Per-document invitations and versioned comments. Only invitation hashes persist."""
import secrets


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS invitations(
        id TEXT PRIMARY KEY, doc TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        name TEXT NOT NULL, role TEXT NOT NULL, hashed TEXT NOT NULL UNIQUE, UNIQUE(doc,name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS feedback(
        doc TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        name TEXT NOT NULL, version INTEGER NOT NULL, note TEXT NOT NULL, created INTEGER NOT NULL)""")


def manage(db,op,data,fingerprint):
    doc=data.get("id")
    if not isinstance(doc,str) or not db.execute("SELECT 1 FROM documents WHERE id=?",(doc,)).fetchone():
        return 404,{"error":"Document expired or revoked."}
    if op=="members":
        return 200,{"items":[dict(r) for r in db.execute("SELECT id,name,role FROM invitations WHERE doc=? ORDER BY name",(doc,))]}
    if op=="remove":
        return 200,{"removed":bool(db.execute("DELETE FROM invitations WHERE id=? AND doc=?",
                                             (str(data.get("member")),doc)).rowcount)}
    role,name=data.get("role"),data.get("name")
    if (role not in ("view","comment","edit") or not isinstance(name,str)
            or not 1<=len(name.strip())<=64 or not name.isprintable()):
        raise ValueError()
    if (db.execute("SELECT count(*) FROM invitations WHERE doc=?",(doc,)).fetchone()[0]>=50 or
        db.execute("SELECT 1 FROM invitations WHERE doc=? AND name=?",(doc,name.strip())).fetchone()):
        return 409,{"error":"Choose a unique label and keep at most 50 invitations."}
    token=secrets.token_urlsafe(32)
    db.execute("INSERT INTO invitations VALUES(?,?,?,?,?)",
               (secrets.token_hex(16),doc,name.strip(),role,fingerprint(token)))
    return 201,{"token":token}


def comment(db,row,member,data,now):
    if not member or member["role"] not in ("comment","edit"):
        return 403,{"error":"Use a named comment or edit invitation."}
    note=data.get("note")
    if not isinstance(note,str) or not 1<=len(note.strip())<=1000 or "\0" in note:
        raise ValueError()
    if type(data.get("version")) is not int or data["version"]!=row["version"]:
        return 409,{"error":"Read the new revision before commenting."}
    if db.execute("SELECT count(*) FROM feedback WHERE doc=?",(row["id"],)).fetchone()[0]>=200:
        return 409,{"error":"The discussion reached its limit."}
    db.execute("INSERT INTO feedback VALUES(?,?,?,?,?)",(row["id"],member["name"],row["version"],note.strip(),now))
    return 201,{"saved":True}
